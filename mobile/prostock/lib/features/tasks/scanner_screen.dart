import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../../core/api_exception.dart';
import '../../core/theme.dart';
import 'qr_frame.dart';
import 'task_models.dart';
import 'tasks_repository.dart';

/// Вкладка «Сканер»: камера з рамкою, станами
/// «збігається / не збігається» і нижньою панеллю дій.
///
/// Фази: сканування QR полиці поточного кроку, потім QR LPN-контейнера.
/// На платформах без камери (десктоп) працюють демо-кнопки та ручне введення.
class ScannerScreen extends StatefulWidget {
  const ScannerScreen({
    super.key,
    required this.repository,
    this.onExit,
    this.isActive = true,
  });

  final TasksApi repository;
  final VoidCallback? onExit;
  final bool isActive;

  @override
  State<ScannerScreen> createState() => _ScannerScreenState();
}

enum _Phase { shelf, lpn }

enum _ScanState { idle, success, error }

const _dark = Color(0xFF262B1D);
const _frameIdle = Color(0xFFF5F5F0);
const _frameSuccess = Color(0xFF57A773);
const _frameError = Color(0xFFB04A4A);

class _ScannerScreenState extends State<ScannerScreen> {
  static bool get _cameraSupported =>
      !kIsWeb && (Platform.isAndroid || Platform.isIOS);

  MobileScannerController? _camera;

  WarehouseTask? _task;
  List<LpnContainer> _lpns = const [];
  bool _loading = true;
  String? _loadError;

  _Phase _phase = _Phase.shelf;
  _ScanState _state = _ScanState.idle;
  bool _busy = false;
  bool _flash = false;
  String? _scanError;
  String _scannedQr = '';
  ScanResult? _shelfResult;
  bool _stepDone = false;

  @override
  void initState() {
    super.initState();
    if (_cameraSupported) {
      _camera = MobileScannerController(
        formats: const [BarcodeFormat.qrCode],
        facing: CameraFacing.back,
      );
      if (widget.isActive) _camera!.start();
    }
    _load();
  }

  @override
  void didUpdateWidget(ScannerScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    final camera = _camera;
    if (camera == null) return;
    if (widget.isActive && !oldWidget.isActive) {
      camera.start();
    } else if (!widget.isActive && oldWidget.isActive) {
      camera.stop();
    }
  }

  @override
  void dispose() {
    _camera?.dispose();
    super.dispose();
  }

  void _onDetect(BarcodeCapture capture) {
    if (_state != _ScanState.idle || _busy || _stepDone) return;
    for (final barcode in capture.barcodes) {
      final value = barcode.rawValue;
      if (value != null && value.isNotEmpty) {
        _scan(value);
        break;
      }
    }
  }

  WarehouseTaskStep? get _step => _task?.currentStep;

  LpnContainer? get _expectedLpn {
    final shelfId = _step?.targetShelfId;
    if (shelfId == null) return null;
    for (final lpn in _lpns) {
      if (lpn.shelfId == shelfId) return lpn;
    }
    return null;
  }

  String get _expectedCode => switch (_phase) {
        _Phase.shelf => _step?.targetShelfCode ?? '—',
        _Phase.lpn => _expectedLpn?.qr ?? '—',
      };

  String? get _expectedQr => switch (_phase) {
        _Phase.shelf => _step?.targetShelfQr,
        _Phase.lpn => _expectedLpn?.qr,
      };

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _loadError = null;
    });
    try {
      final tasks = await widget.repository.queue();
      if (!mounted) return;
      WarehouseTask? active;
      for (final task in tasks) {
        if (task.status == TaskStatus.inProgress && task.currentStep != null) {
          active = task;
          break;
        }
      }
      if (active == null) {
        for (final task in tasks) {
          if (!task.status.isFinished && task.currentStep != null) {
            active = task;
            break;
          }
        }
      }
      var lpns = const <LpnContainer>[];
      if (active != null && active.inboundOrderId > 0) {
        try {
          lpns = await widget.repository.lpnContainers(active.inboundOrderId);
        } on ApiException {
          lpns = const [];
        }
      }
      if (!mounted) return;
      setState(() {
        _task = active;
        _lpns = lpns;
        _loading = false;
        _phase = _Phase.shelf;
        _state = _ScanState.idle;
        _stepDone = false;
        _shelfResult = null;
        _scanError = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _loadError = e.message;
        _loading = false;
      });
    }
  }

  void _reset() {
    setState(() {
      _state = _ScanState.idle;
      _scanError = null;
      _scannedQr = '';
    });
  }

  Future<void> _scan(String qr) async {
    final value = qr.trim();
    final task = _task;
    final step = _step;
    if (value.isEmpty || task == null || step == null || _busy) return;

    setState(() {
      _busy = true;
      _scannedQr = value;
      _scanError = null;
    });

    if (_phase == _Phase.shelf) {
      if (value.toUpperCase().startsWith('LPN-')) {
        HapticFeedback.heavyImpact();
        setState(() {
          _scanError = 'Це QR-код контейнера. Спершу відскануйте QR полиці.';
          _state = _ScanState.error;
          _busy = false;
        });
        return;
      }
      try {
        final result = await widget.repository.scan(task.id, step.id, value);
        if (!mounted) return;
        HapticFeedback.mediumImpact();
        setState(() {
          _shelfResult = result;
          _state = _ScanState.success;
          _busy = false;
        });
      } on ApiException catch (e) {
        if (!mounted) return;
        HapticFeedback.heavyImpact();
        setState(() {
          _scanError = e.message;
          _state = _ScanState.error;
          _busy = false;
        });
      }
      return;
    }

    final expected = _expectedLpn;
    if (expected == null || value != expected.qr) {
      HapticFeedback.heavyImpact();
      setState(() {
        _scanError = expected == null
            ? 'Для цього кроку немає очікуваного контейнера.'
            : 'Не збігається з очікуваним об\'єктом.';
        _state = _ScanState.error;
        _busy = false;
      });
      return;
    }

    try {
      await widget.repository.completeStep(task.id, step.id);
      if (!mounted) return;
      HapticFeedback.mediumImpact();
      setState(() {
        _stepDone = true;
        _state = _ScanState.success;
        _busy = false;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _scanError = e.message;
        _state = _ScanState.error;
        _busy = false;
      });
    }
  }

  Future<void> _confirmWithoutLpn() async {
    final task = _task;
    final step = _step;
    if (task == null || step == null || _busy) return;
    setState(() => _busy = true);
    try {
      await widget.repository.completeStep(task.id, step.id);
      if (!mounted) return;
      HapticFeedback.mediumImpact();
      setState(() {
        _stepDone = true;
        _busy = false;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _scanError = e.message;
        _state = _ScanState.error;
        _busy = false;
      });
    }
  }

  Future<void> _manualEntry() async {
    final controller = TextEditingController();
    final qr = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('Ввести код вручну'),
        content: TextField(
          controller: controller,
          autofocus: true,
          decoration: InputDecoration(
            labelText: _phase == _Phase.shelf ? 'QR-код полиці' : 'QR-код контейнера',
            hintText: _expectedCode,
          ),
          onSubmitted: (value) => Navigator.of(dialogContext).pop(value),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop(),
            child: const Text('Скасувати'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(dialogContext).pop(controller.text),
            child: const Text('Перевірити'),
          ),
        ],
      ),
    );
    if (qr != null && qr.trim().isNotEmpty) await _scan(qr);
  }

  void _reportProblem() {
    showDialog<void>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('Проблема з кроком'),
        content: const Text(
          'Повідомте менеджера складу про проблему: пошкоджений товар, '
          'зайнята полиця або нечитабельний QR-код.',
        ),
        actions: [
          FilledButton(
            onPressed: () => Navigator.of(dialogContext).pop(),
            child: const Text('Зрозуміло'),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Expanded(
          child: Container(
            width: double.infinity,
            color: _dark,
            child: _loading
                ? const Center(
                    child: CircularProgressIndicator(color: _frameIdle),
                  )
                : _loadError != null
                    ? _LoadError(message: _loadError!, onRetry: _load)
                    : _task == null || _step == null
                        ? _NoActiveTask(onExit: widget.onExit)
                        : _buildScannerArea(),
          ),
        ),
        if (!_loading && _loadError == null && _task != null && _step != null)
          _buildSheet(),
      ],
    );
  }

  Widget _buildScannerArea() {
    final camera = _camera;
    if (camera == null) return _buildViewfinder();
    return Stack(
      fit: StackFit.expand,
      children: [
        MobileScanner(
          controller: camera,
          onDetect: _onDetect,
          errorBuilder: (context, error) => Center(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: Text(
                'Камера недоступна: ${error.errorCode.name}. '
                'Скористайтеся демо-кнопками або ручним введенням.',
                textAlign: TextAlign.center,
                style: const TextStyle(color: _frameIdle),
              ),
            ),
          ),
        ),
        _buildViewfinder(),
      ],
    );
  }

  Widget _buildViewfinder() {
    final frameColor = switch (_state) {
      _ScanState.idle => _frameIdle,
      _ScanState.success => _frameSuccess,
      _ScanState.error => _frameError,
    };
    final hint = switch (_state) {
      _ScanState.idle => 'Наведіть камеру на QR-код',
      _ScanState.success => 'Збігається ✓ (вібрація)',
      _ScanState.error => 'Не збігається',
    };
    final pillText = _stepDone
        ? 'Крок підтверджено'
        : switch (_phase) {
            _Phase.shelf => 'Скануємо: полиця $_expectedCode',
            _Phase.lpn => 'Скануємо: контейнер $_expectedCode',
          };

    return Column(
      children: [
        SafeArea(
          bottom: false,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            child: Row(
              children: [
                _RoundButton(
                  icon: Icons.close,
                  onTap: widget.onExit,
                ),
                Expanded(
                  child: Center(
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 14,
                        vertical: 7,
                      ),
                      decoration: BoxDecoration(
                        color: Colors.black.withValues(alpha: 0.35),
                        borderRadius: BorderRadius.circular(999),
                      ),
                      child: Text(
                        pillText,
                        style: const TextStyle(
                          color: _frameIdle,
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                  ),
                ),
                _RoundButton(
                  icon: _flash ? Icons.flash_on : Icons.flash_off,
                  onTap: () {
                    setState(() => _flash = !_flash);
                    _camera?.toggleTorch();
                  },
                ),
              ],
            ),
          ),
        ),
        Expanded(
          child: Center(
            child: SizedBox(
              width: 240,
              height: 240,
              child: CustomPaint(
                painter: QrFramePainter(color: frameColor),
                child: _state == _ScanState.idle
                    ? Center(
                        child: Container(
                          width: 180,
                          height: 2,
                          color: _frameIdle.withValues(alpha: 0.8),
                        ),
                      )
                    : Center(
                        child: Container(
                          width: 64,
                          height: 64,
                          decoration: BoxDecoration(
                            shape: BoxShape.circle,
                            color: _state == _ScanState.success
                                ? _frameSuccess
                                : _frameError,
                          ),
                          child: Icon(
                            _state == _ScanState.success
                                ? Icons.check
                                : Icons.close,
                            color: Colors.white,
                            size: 32,
                          ),
                        ),
                      ),
              ),
            ),
          ),
        ),
        Padding(
          padding: const EdgeInsets.only(bottom: 24),
          child: Text(
            hint,
            style: TextStyle(
              color: _frameIdle.withValues(alpha: 0.85),
              fontSize: 13,
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildSheet() {
    return Container(
      width: double.infinity,
      decoration: const BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
      padding: const EdgeInsets.fromLTRB(16, 10, 16, 16),
      child: SafeArea(
        top: false,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Center(
              child: Container(
                width: 40,
                height: 4,
                decoration: BoxDecoration(
                  color: AppColors.border,
                  borderRadius: BorderRadius.circular(999),
                ),
              ),
            ),
            const SizedBox(height: 14),
            if (_stepDone) ..._doneSheet(),
            if (!_stepDone && _state == _ScanState.idle) ..._idleSheet(),
            if (!_stepDone && _state == _ScanState.success) ..._shelfOkSheet(),
            if (!_stepDone && _state == _ScanState.error) ..._errorSheet(),
          ],
        ),
      ),
    );
  }

  List<Widget> _idleSheet() {
    final demoQr = _expectedQr;
    return [
      Row(
        children: [
          Container(
            width: 40,
            height: 40,
            decoration: BoxDecoration(
              color: AppColors.iconSoft,
              borderRadius: BorderRadius.circular(10),
            ),
            child: Icon(
              _phase == _Phase.shelf ? Icons.location_on_outlined : Icons.inventory_2_outlined,
              color: AppColors.primary,
            ),
          ),
          const SizedBox(width: 12),
          Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text(
                'Що очікуємо',
                style: TextStyle(color: AppColors.muted, fontSize: 12),
              ),
              Text(
                _expectedCode,
                style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
              ),
            ],
          ),
        ],
      ),
      const SizedBox(height: 12),
      Row(
        children: [
          Expanded(
            child: _DemoButton(
              label: 'Демо: правильний QR',
              onTap: demoQr == null || _busy ? null : () => _scan(demoQr),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: _DemoButton(
              label: 'Демо: інший QR',
              onTap: _busy ? null : () => _scan('DEMO-ІНШИЙ-QR'),
            ),
          ),
        ],
      ),
      const SizedBox(height: 8),
      OutlinedButton.icon(
        onPressed: _busy ? null : _manualEntry,
        icon: const Icon(Icons.keyboard, size: 18),
        label: const Text('Ввести код вручну'),
      ),
    ];
  }

  List<Widget> _shelfOkSheet() {
    final result = _shelfResult;
    final hasLpn = _expectedLpn != null;
    return [
      _SheetBanner(
        title: 'Полицю підтверджено',
        subtitle: result == null
            ? 'QR $_expectedCode'
            : 'QR ${result.shelfCode} · стелаж ${result.rackCode}',
        isError: false,
      ),
      const SizedBox(height: 12),
      FilledButton.icon(
        onPressed: _busy
            ? null
            : hasLpn
                ? () => setState(() {
                      _phase = _Phase.lpn;
                      _state = _ScanState.idle;
                      _scannedQr = '';
                    })
                : _confirmWithoutLpn,
        icon: Icon(hasLpn ? Icons.photo_camera : Icons.check, size: 18),
        label: Text(hasLpn ? 'Сканувати LPN' : 'Підтвердити крок'),
      ),
    ];
  }

  List<Widget> _errorSheet() {
    final isShelf = _phase == _Phase.shelf;
    return [
      _SheetBanner(
        title: isShelf ? 'Полицю не підтверджено' : 'Контейнер не підтверджено',
        subtitle: _scanError ?? 'Не збігається з очікуваним об\'єктом',
        isError: true,
      ),
      const SizedBox(height: 12),
      _ExpectedRow(label: 'Очікували', value: _expectedCode),
      const SizedBox(height: 6),
      _ExpectedRow(label: 'Відскановано', value: _scannedQr, isError: true),
      const SizedBox(height: 12),
      FilledButton.icon(
        onPressed: _busy ? null : _reset,
        icon: const Icon(Icons.refresh, size: 18),
        label: const Text('Сканувати ще раз'),
      ),
      const SizedBox(height: 8),
      OutlinedButton.icon(
        onPressed: _reportProblem,
        style: OutlinedButton.styleFrom(
          foregroundColor: AppColors.danger,
          side: const BorderSide(color: AppColors.danger),
        ),
        icon: const Icon(Icons.warning_amber, size: 18),
        label: const Text('Повідомити про проблему'),
      ),
    ];
  }

  List<Widget> _doneSheet() {
    final lpn = _expectedLpn;
    final result = _shelfResult;
    return [
      _SheetBanner(
        title: lpn != null ? 'Контейнер підтверджено' : 'Крок підтверджено',
        subtitle: 'Збігається з очікуваним об\'єктом',
        isError: false,
      ),
      const SizedBox(height: 12),
      Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: AppColors.background,
          borderRadius: BorderRadius.circular(10),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              result?.shelfCode ?? _step?.targetShelfCode ?? '',
              style: const TextStyle(fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 2),
            Text(
              'Стелаж ${result?.rackCode ?? lpn?.rackCode ?? ''} · полиця ${result?.shelfCode ?? _step?.targetShelfCode ?? ''}',
              style: const TextStyle(color: AppColors.muted, fontSize: 12),
            ),
          ],
        ),
      ),
      const SizedBox(height: 12),
      FilledButton(
        onPressed: widget.onExit,
        child: const Text('На головну'),
      ),
    ];
  }
}

class _RoundButton extends StatelessWidget {
  const _RoundButton({required this.icon, this.onTap});

  final IconData icon;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Colors.black.withValues(alpha: 0.35),
      shape: const CircleBorder(),
      child: InkWell(
        onTap: onTap,
        customBorder: const CircleBorder(),
        child: Padding(
          padding: const EdgeInsets.all(8),
          child: Icon(icon, color: _frameIdle, size: 20),
        ),
      ),
    );
  }
}

class _DemoButton extends StatelessWidget {
  const _DemoButton({required this.label, this.onTap});

  final String label;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return OutlinedButton(
      onPressed: onTap,
      style: OutlinedButton.styleFrom(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
        minimumSize: Size.zero,
        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
        textStyle: const TextStyle(fontSize: 11),
        side: const BorderSide(color: AppColors.border),
        foregroundColor: AppColors.muted,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
      ),
      child: Text(label, maxLines: 1, overflow: TextOverflow.ellipsis),
    );
  }
}

class _SheetBanner extends StatelessWidget {
  const _SheetBanner({
    required this.title,
    required this.subtitle,
    required this.isError,
  });

  final String title;
  final String subtitle;
  final bool isError;

  @override
  Widget build(BuildContext context) {
    final color = isError ? AppColors.danger : AppColors.success;
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: isError ? AppColors.danger.withValues(alpha: 0.06) : AppColors.successSoft,
        border: Border.all(color: color.withValues(alpha: 0.5)),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Row(
        children: [
          Icon(
            isError ? Icons.cancel_outlined : Icons.check_circle_outline,
            color: color,
            size: 22,
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  style: TextStyle(color: color, fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 2),
                Text(
                  subtitle,
                  style: TextStyle(color: color, fontSize: 12),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _ExpectedRow extends StatelessWidget {
  const _ExpectedRow({
    required this.label,
    required this.value,
    this.isError = false,
  });

  final String label;
  final String value;
  final bool isError;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        Icon(
          isError ? Icons.close : Icons.location_on_outlined,
          size: 16,
          color: isError ? AppColors.danger : AppColors.muted,
        ),
        const SizedBox(width: 8),
        Text(label, style: const TextStyle(color: AppColors.muted, fontSize: 13)),
        const Spacer(),
        Text(
          value,
          style: TextStyle(
            fontWeight: FontWeight.w700,
            fontSize: 13,
            color: isError ? AppColors.danger : AppColors.text,
          ),
        ),
      ],
    );
  }
}

class _LoadError extends StatelessWidget {
  const _LoadError({required this.message, required this.onRetry});

  final String message;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              message,
              textAlign: TextAlign.center,
              style: const TextStyle(color: _frameIdle),
            ),
            const SizedBox(height: 12),
            OutlinedButton(
              onPressed: onRetry,
              style: OutlinedButton.styleFrom(
                foregroundColor: _frameIdle,
                side: const BorderSide(color: _frameIdle),
              ),
              child: const Text('Спробувати ще раз'),
            ),
          ],
        ),
      ),
    );
  }
}

class _NoActiveTask extends StatelessWidget {
  const _NoActiveTask({this.onExit});

  final VoidCallback? onExit;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.qr_code_scanner, size: 48, color: _frameIdle),
            const SizedBox(height: 12),
            const Text(
              'Немає активних завдань',
              textAlign: TextAlign.center,
              style: TextStyle(
                color: _frameIdle,
                fontSize: 18,
                fontWeight: FontWeight.w600,
              ),
            ),
            const SizedBox(height: 6),
            Text(
              'Візьміть завдання в роботу, щоб сканувати полиці.',
              textAlign: TextAlign.center,
              style: TextStyle(color: _frameIdle.withValues(alpha: 0.7)),
            ),
            const SizedBox(height: 16),
            OutlinedButton(
              onPressed: onExit,
              style: OutlinedButton.styleFrom(
                foregroundColor: _frameIdle,
                side: const BorderSide(color: _frameIdle),
              ),
              child: const Text('До черги'),
            ),
          ],
        ),
      ),
    );
  }
}

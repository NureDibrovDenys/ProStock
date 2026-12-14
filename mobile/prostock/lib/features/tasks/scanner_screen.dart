import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../../core/api_exception.dart';
import '../../core/theme.dart';
import 'pick_quantity.dart';
import 'qr_frame.dart';
import 'task_models.dart';
import 'tasks_repository.dart';

/// Вкладка «Сканер»: камера з рамкою, станами
/// «збігається / не збігається» і нижньою панеллю дій.
///
/// Фази кроку: QR LPN-контейнера, потім QR цільової полиці, потім підтвердження.
/// Обидва сканування перевіряє сервер і запам'ятовує, тож перерваний крок
/// продовжується з потрібної фази. Без камери (десктоп) - ручне введення,
/// у debug-збірці ще й демо-кнопки.
class ScannerScreen extends StatefulWidget {
  const ScannerScreen({
    super.key,
    required this.repository,
    this.onExit,
    this.isActive = true,
    this.onScanShelf,
  });

  final TasksApi repository;
  final VoidCallback? onExit;
  final bool isActive;

  /// Без активного завдання сканер може показати вміст полиці.
  final VoidCallback? onScanShelf;

  @override
  State<ScannerScreen> createState() => _ScannerScreenState();
}

enum _ScanState { idle, success, error }

/// Демо-кнопки «правильний / інший QR» - лише для розробки.
const _showDemoButtons = !kReleaseMode;

const _dark = Color(0xFF262B1D);
const _frameIdle = Color(0xFFF5F5F0);
const _frameSuccess = Color(0xFF57A773);
const _frameError = Color(0xFFB04A4A);

class _ScannerScreenState extends State<ScannerScreen> {
  static bool get _cameraSupported =>
      !kIsWeb && (Platform.isAndroid || Platform.isIOS);

  MobileScannerController? _camera;

  WarehouseTask? _task;
  bool _loading = true;
  String? _loadError;

  _ScanState _state = _ScanState.idle;
  bool _busy = false;
  bool _flash = false;
  String? _scanError;
  String _scannedQr = '';

  /// Фаза, у якій сталася помилка (щоб показати, що саме не підтверджено).
  StepPhase? _errorPhase;
  ScanResult? _shelfResult;

  /// Щойно підтверджений крок і чи лишилися ще кроки в завданні.
  WarehouseTaskStep? _doneStep;
  bool _taskCompleted = false;

  /// Фактично відібрана кількість (лише для відбору) і крок, для якого її введено.
  TextEditingController? _quantity;
  int? _quantityStepId;

  @override
  void initState() {
    super.initState();
    if (_cameraSupported) {
      // Камеру запускає сам віджет MobileScanner, коли з'явиться на екрані;
      // ручний start() тут падав із controllerNotAttached.
      _camera = MobileScannerController(
        formats: const [BarcodeFormat.qrCode],
        facing: CameraFacing.back,
        autoStart: widget.isActive,
      );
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
    _quantity?.dispose();
    super.dispose();
  }

  bool get _isPicking => _task?.isPicking ?? false;

  /// Поле кількості свого кроку: для нового кроку - новий контролер з плановою кількістю.
  /// Новий створюємо, а не переписуємо старий, бо це відбувається під час build.
  TextEditingController _quantityFor(WarehouseTaskStep step) {
    final current = _quantity;
    if (current != null && _quantityStepId == step.id) return current;
    final created = TextEditingController(text: formatQuantity(step.plannedQuantity));
    _quantity = created;
    _quantityStepId = step.id;
    if (current != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) => current.dispose());
    }
    return created;
  }

  bool get _stepDone => _doneStep != null;

  /// Камера ловить код лише тоді, коли сканер чекає на LPN або полицю.
  bool get _awaitingScan =>
      _state == _ScanState.idle &&
      !_busy &&
      !_stepDone &&
      (_phase == StepPhase.lpn || _phase == StepPhase.shelf);

  void _onDetect(BarcodeCapture capture) {
    if (!_awaitingScan) return;
    for (final barcode in capture.barcodes) {
      final value = barcode.rawValue;
      if (value != null && value.isNotEmpty) {
        _scan(value);
        break;
      }
    }
  }

  WarehouseTaskStep? get _step => _task?.currentStep;

  /// Фазу визначає сервер: що з LPN і полицею вже відскановано.
  StepPhase get _phase => _step?.phase ?? StepPhase.done;

  String get _shelfLabel {
    final step = _step;
    if (step == null) return '—';
    final shelf = step.targetShelfCode ?? '—';
    return step.targetRackCode == null ? shelf : '${step.targetRackCode} · $shelf';
  }

  String _expectedCodeFor(StepPhase phase) => switch (phase) {
        StepPhase.lpn => _step?.lpnQr ?? '—',
        _ => _shelfLabel,
      };

  String get _expectedCode => _expectedCodeFor(_phase);

  String? get _expectedQr => switch (_phase) {
        StepPhase.lpn => _step?.lpnQr,
        StepPhase.shelf => _step?.targetShelfQr,
        _ => null,
      };

  /// Активне завдання з невиконаним кроком - лише те, що комірник уже взяв у роботу.
  /// Нові завдання з черги сканер не підхоплює: інакше скан полиці «просто подивитись»
  /// закріпив би чуже завдання за комірником.
  Future<WarehouseTask?> _findActiveTask() async {
    final page = await widget.repository.queue();
    final candidates = page.items.where((task) => task.status == TaskStatus.inProgress);
    for (final candidate in candidates) {
      if (candidate.totalSteps > 0 && candidate.completedSteps >= candidate.totalSteps) {
        continue;
      }
      // У черзі кроків немає: беремо повне завдання
      final task = await widget.repository.task(candidate.id);
      if (task.currentStep != null) return task;
    }
    return null;
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _loadError = null;
    });
    try {
      final active = await _findActiveTask();
      if (!mounted) return;
      setState(() {
        _task = active;
        _loading = false;
        _state = _ScanState.idle;
        _doneStep = null;
        _taskCompleted = false;
        _shelfResult = null;
        _scanError = null;
        _errorPhase = null;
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
      _errorPhase = null;
      _scannedQr = '';
    });
  }

  void _fail(String message, StepPhase phase) {
    HapticFeedback.heavyImpact();
    setState(() {
      _scanError = message;
      _errorPhase = phase;
      _state = _ScanState.error;
      _busy = false;
    });
  }

  /// Сканування в поточній фазі: LPN або QR полиці. Перевіряє сервер.
  Future<void> _scan(String qr) async {
    final value = qr.trim();
    final task = _task;
    final step = _step;
    final phase = _phase;
    if (value.isEmpty || task == null || step == null || _busy) return;
    if (phase != StepPhase.lpn && phase != StepPhase.shelf) return;

    setState(() {
      _busy = true;
      _scannedQr = value;
      _scanError = null;
    });

    try {
      if (_isPicking) {
        // Відбір: і полицю, і LPN перевіряє один ендпоінт, порядок - полиця, потім LPN.
        final result = await widget.repository.scan(task.id, step.id, value);
        if (!mounted) return;
        HapticFeedback.mediumImpact();
        setState(() {
          _task = task.withStep(
            phase == StepPhase.shelf
                ? step.copyWith(shelfConfirmedAt: DateTime.now())
                : step.copyWith(lpnAcceptedAt: DateTime.now()),
          );
          if (phase == StepPhase.shelf) _shelfResult = result;
          _state = _ScanState.success;
          _busy = false;
        });
      } else if (phase == StepPhase.lpn) {
        final result = await widget.repository.acceptLpn(task.id, step.id, value);
        if (!mounted) return;
        HapticFeedback.mediumImpact();
        setState(() {
          _task = task.withStep(
            step.copyWith(lpnAcceptedAt: result.acceptedAt, lpnStatus: result.lpnStatus),
          );
          _state = _ScanState.success;
          _busy = false;
        });
      } else {
        final result = await widget.repository.scan(task.id, step.id, value);
        if (!mounted) return;
        HapticFeedback.mediumImpact();
        setState(() {
          _task = task.withStep(step.copyWith(shelfConfirmedAt: DateTime.now()));
          _shelfResult = result;
          _state = _ScanState.success;
          _busy = false;
        });
      }
    } on ApiException catch (e) {
      if (!mounted) return;
      _fail(e.message, phase);
    }
  }

  /// Третя фаза: обидва сканування є. Розміщення - товар LPN зараховується на полицю;
  /// відбір - списується фактично взята кількість.
  Future<void> _confirmStep() async {
    final task = _task;
    final step = _step;
    if (task == null || step == null || _busy) return;
    String? actual;
    if (_isPicking) {
      final text = _quantityFor(step).text;
      if (validatePickQuantity(text, step.plannedQuantity) != null) {
        setState(() {});
        return;
      }
      actual = normalizeQuantity(text);
    }
    setState(() => _busy = true);
    try {
      final updated = await widget.repository.completeStep(
        task.id,
        step.id,
        actualQuantity: actual,
      );
      if (!mounted) return;
      HapticFeedback.mediumImpact();
      setState(() {
        _doneStep = updated.stepById(step.id) ?? step;
        _taskCompleted = updated.currentStep == null;
        _task = updated;
        _state = _ScanState.success;
        _busy = false;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      _fail(e.message, StepPhase.confirm);
    }
  }

  /// Наступний крок того самого завдання.
  void _nextStep() {
    setState(() {
      _doneStep = null;
      _shelfResult = null;
      _state = _ScanState.idle;
      _scannedQr = '';
    });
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
            labelText: _phase == StepPhase.lpn ? 'QR-код LPN-контейнера' : 'QR-код полиці',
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
    // Після останнього кроку поточного кроку вже немає, але показуємо підсумок
    final hasWork = _task != null && (_step != null || _stepDone);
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
                    : !hasWork
                        ? _NoActiveTask(onExit: widget.onExit, onScanShelf: widget.onScanShelf)
                        : _buildScannerArea(),
          ),
        ),
        if (!_loading && _loadError == null && hasWork) _buildSheet(),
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
                'Введіть код вручну.',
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
        ? (_isPicking ? 'Товар відібрано' : 'Товар на полиці')
        : _isPicking
            ? switch (_phase) {
                StepPhase.shelf => 'Крок 1/3 · полиця $_expectedCode',
                StepPhase.lpn => 'Крок 2/3 · LPN $_expectedCode',
                StepPhase.confirm || StepPhase.done => 'Крок 3/3 · кількість',
              }
            : switch (_phase) {
                StepPhase.lpn => 'Крок 1/3 · LPN $_expectedCode',
                StepPhase.shelf => 'Крок 2/3 · полиця $_expectedCode',
                StepPhase.confirm || StepPhase.done => 'Крок 3/3 · підтвердження',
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
            if (_stepDone)
              ..._doneSheet()
            else if (_state == _ScanState.error)
              ..._errorSheet()
            else if (_phase == StepPhase.confirm)
              ..._confirmSheet()
            else if (_isPicking && _phase == StepPhase.lpn && _state == _ScanState.success)
              ..._shelfOkSheet()
            else if (!_isPicking && _phase == StepPhase.shelf && _state == _ScanState.success)
              ..._lpnOkSheet()
            else
              ..._idleSheet(),
          ],
        ),
      ),
    );
  }

  /// Що в контейнері: товар і кількість кроку.
  Widget _stepSummary() {
    final step = _step;
    if (step == null) return const SizedBox.shrink();
    final quantity = formatQuantity(step.plannedQuantity);
    return Text(
      _isPicking
          ? '${step.productName} · взяти $quantity од.'
          : '${step.productName} · $quantity од.',
      style: const TextStyle(color: AppColors.muted, fontSize: 12),
    );
  }

  List<Widget> _idleSheet() {
    final demoQr = _expectedQr;
    final isLpn = _phase == StepPhase.lpn;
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
              isLpn ? Icons.inventory_2_outlined : Icons.location_on_outlined,
              color: AppColors.primary,
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  isLpn ? 'Відскануйте LPN контейнера' : 'Відскануйте QR полиці',
                  style: const TextStyle(color: AppColors.muted, fontSize: 12),
                ),
                Text(
                  _expectedCode,
                  style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
                ),
                _stepSummary(),
              ],
            ),
          ),
        ],
      ),
      const SizedBox(height: 12),
      if (_showDemoButtons) ...[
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
      ],
      OutlinedButton.icon(
        onPressed: _busy ? null : _manualEntry,
        icon: const Icon(Icons.keyboard, size: 18),
        label: const Text('Ввести код вручну'),
      ),
    ];
  }

  /// LPN прийнято: несіть контейнер на цільову полицю.
  List<Widget> _lpnOkSheet() {
    return [
      _SheetBanner(
        title: 'Контейнер прийнято',
        subtitle: '${_step?.lpnQr ?? ''} · несіть на полицю $_shelfLabel',
        isError: false,
      ),
      const SizedBox(height: 8),
      _stepSummary(),
      const SizedBox(height: 12),
      FilledButton.icon(
        onPressed: _busy ? null : _reset,
        icon: const Icon(Icons.photo_camera, size: 18),
        label: const Text('Сканувати полицю'),
      ),
    ];
  }

  /// Відбір: полицю підтверджено, тепер візьміть потрібний контейнер.
  List<Widget> _shelfOkSheet() {
    return [
      _SheetBanner(
        title: 'Полицю підтверджено',
        subtitle: 'Полиця $_shelfLabel · знайдіть контейнер ${_step?.lpnQr ?? ''}',
        isError: false,
      ),
      const SizedBox(height: 8),
      _stepSummary(),
      const SizedBox(height: 12),
      FilledButton.icon(
        onPressed: _busy ? null : _reset,
        icon: const Icon(Icons.photo_camera, size: 18),
        label: const Text('Сканувати LPN'),
      ),
    ];
  }

  /// Обидва сканування є: лишилося підтвердити крок (для відбору - з кількістю).
  List<Widget> _confirmSheet() {
    final result = _shelfResult;
    final step = _step;
    final quantity = _isPicking && step != null ? _quantityFor(step) : null;
    return [
      _SheetBanner(
        title: _isPicking && step?.hasLpn == true ? 'Контейнер знайдено' : 'Полицю підтверджено',
        subtitle: _isPicking && step?.hasLpn == true
            ? '${step!.lpnQr} · полиця $_shelfLabel'
            : result == null
                ? 'Полиця $_shelfLabel'
                : 'Полиця ${result.rackCode} · ${result.shelfCode}',
        isError: false,
      ),
      const SizedBox(height: 8),
      _stepSummary(),
      const SizedBox(height: 12),
      if (quantity != null && step != null) ...[
        PickQuantityField(
          controller: quantity,
          plannedQuantity: step.plannedQuantity,
          enabled: !_busy,
          onChanged: (_) => setState(() {}),
        ),
        const SizedBox(height: 12),
      ],
      FilledButton.icon(
        onPressed: _busy ||
                (quantity != null &&
                    step != null &&
                    validatePickQuantity(quantity.text, step.plannedQuantity) != null)
            ? null
            : _confirmStep,
        icon: const Icon(Icons.check, size: 18),
        label: Text(_isPicking ? 'Підтвердити відбір' : 'Підтвердити крок'),
      ),
    ];
  }

  List<Widget> _errorSheet() {
    final phase = _errorPhase ?? _phase;
    final title = switch (phase) {
      StepPhase.lpn => 'Контейнер не прийнято',
      StepPhase.shelf => 'Полицю не підтверджено',
      _ => 'Крок не підтверджено',
    };
    return [
      _SheetBanner(
        title: title,
        subtitle: _scanError ?? 'Не збігається з очікуваним об\'єктом',
        isError: true,
      ),
      const SizedBox(height: 12),
      if (phase == StepPhase.lpn || phase == StepPhase.shelf) ...[
        _ExpectedRow(label: 'Очікували', value: _expectedCodeFor(phase)),
        const SizedBox(height: 6),
        _ExpectedRow(label: 'Відскановано', value: _scannedQr, isError: true),
        const SizedBox(height: 12),
      ],
      FilledButton.icon(
        onPressed: _busy ? null : _reset,
        icon: const Icon(Icons.refresh, size: 18),
        label: Text(phase == StepPhase.confirm ? 'Назад' : 'Сканувати ще раз'),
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
    final done = _doneStep!;
    final shelf = done.targetRackCode == null
        ? done.targetShelfCode ?? ''
        : '${done.targetRackCode} · ${done.targetShelfCode ?? ''}';
    return [
      _SheetBanner(
        title: _taskCompleted ? 'Завдання виконано' : 'Крок підтверджено',
        subtitle: _isPicking
            ? (_taskCompleted ? 'Усі позиції накладної відібрано' : 'Товар відібрано з полиці')
            : _taskCompleted
                ? 'Усі контейнери на полицях'
                : 'Товар зараховано на полицю',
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
              done.lpnQr ?? done.productName,
              style: const TextStyle(fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 2),
            Text(
              done.isPicking
                  ? '${done.productName} · ${formatQuantity(done.actualQuantity)} з '
                      '${formatQuantity(done.plannedQuantity)} од. ← $shelf'
                  : '${done.productName} · ${done.plannedQuantity} од. → $shelf',
              style: const TextStyle(color: AppColors.muted, fontSize: 12),
            ),
            if (done.shortage > 0) ...[
              const SizedBox(height: 4),
              Text(
                'Нестача ${formatQuantity(done.shortage.toString())} од.',
                style: const TextStyle(
                  color: AppColors.warningChipText,
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
          ],
        ),
      ),
      const SizedBox(height: 12),
      if (_taskCompleted)
        FilledButton(
          onPressed: widget.onExit,
          child: const Text('На головну'),
        )
      else
        FilledButton.icon(
          onPressed: _nextStep,
          icon: const Icon(Icons.arrow_forward, size: 18),
          label: const Text('Наступний крок'),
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
  const _NoActiveTask({this.onExit, this.onScanShelf});

  final VoidCallback? onExit;
  final VoidCallback? onScanShelf;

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
              'Візьміть завдання в роботу або перегляньте вміст полиці за її QR.',
              textAlign: TextAlign.center,
              style: TextStyle(color: _frameIdle.withValues(alpha: 0.7)),
            ),
            const SizedBox(height: 16),
            if (onScanShelf != null) ...[
              FilledButton.icon(
                onPressed: onScanShelf,
                style: FilledButton.styleFrom(
                  backgroundColor: _frameIdle,
                  foregroundColor: _dark,
                ),
                icon: const Icon(Icons.shelves, size: 18),
                label: const Text('Переглянути полицю'),
              ),
              const SizedBox(height: 8),
            ],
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

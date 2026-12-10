import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../../core/api_exception.dart';
import '../../core/theme.dart';
import '../tasks/qr_frame.dart';
import '../tasks/task_detail_screen.dart';
import '../tasks/task_models.dart';
import '../tasks/tasks_repository.dart';

const _dark = Color(0xFF262B1D);
const _frameIdle = Color(0xFFF5F5F0);
const _frameSuccess = Color(0xFF57A773);
const _frameError = Color(0xFFB04A4A);

enum _FreeScanStatus { idle, success, error }

class _PendingMove {
  const _PendingMove({
    required this.label,
    required this.fromShelfLabel,
    required this.quantity,
    this.lpnContainerId,
    this.fromShelfId,
    this.productId,
    this.packageType,
  });

  final String label;
  final String fromShelfLabel;
  final String quantity;
  final int? lpnContainerId;
  final int? fromShelfId;
  final int? productId;
  final String? packageType;
}

/// Вільний сканер із нижнього меню: огляд полиці/LPN і переміщення між полицями.
///
/// Не прив'язаний до черги завдань.
class FreeScannerScreen extends StatefulWidget {
  const FreeScannerScreen({
    super.key,
    required this.repository,
    this.isActive = true,
  });

  final TasksApi repository;
  final bool isActive;

  @override
  State<FreeScannerScreen> createState() => _FreeScannerScreenState();
}

class _FreeScannerScreenState extends State<FreeScannerScreen> {
  static bool get _cameraSupported =>
      !kIsWeb && (Platform.isAndroid || Platform.isIOS);

  MobileScannerController? _camera;

  bool _busy = false;
  bool _flash = false;
  _FreeScanStatus _status = _FreeScanStatus.idle;
  String? _error;
  String? _successMessage;

  ScanLookupResult? _lookup;
  _PendingMove? _pendingMove;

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
  }

  @override
  void didUpdateWidget(FreeScannerScreen oldWidget) {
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

  bool get _awaitingScan =>
      !_busy &&
      _status == _FreeScanStatus.idle &&
      (_pendingMove != null || _lookup == null);

  void _onDetect(BarcodeCapture capture) {
    if (!_awaitingScan) return;
    for (final barcode in capture.barcodes) {
      final value = barcode.rawValue;
      if (value != null && value.isNotEmpty) {
        _handleQr(value);
        break;
      }
    }
  }

  Future<void> _handleQr(String raw) async {
    final qr = raw.trim();
    if (qr.isEmpty || _busy) return;

    setState(() {
      _busy = true;
      _error = null;
      _successMessage = null;
    });

    final move = _pendingMove;
    if (move != null) {
      try {
        final result = await widget.repository.moveStock(
          toShelfQr: qr,
          lpnContainerId: move.lpnContainerId,
          fromShelfId: move.fromShelfId,
          productId: move.productId,
          packageType: move.packageType,
          quantity: move.lpnContainerId == null ? move.quantity : null,
        );
        if (!mounted) return;
        HapticFeedback.mediumImpact();
        setState(() {
          _busy = false;
          _status = _FreeScanStatus.success;
          _pendingMove = null;
          _lookup = null;
          _successMessage =
              '${result.productName} (${result.quantity}) → ${result.toRackCode} · ${result.toShelfCode}';
        });
      } on ApiException catch (e) {
        if (!mounted) return;
        HapticFeedback.heavyImpact();
        setState(() {
          _busy = false;
          _status = _FreeScanStatus.error;
          _error = e.message;
        });
      }
      return;
    }

    try {
      final result = await widget.repository.lookupQr(qr);
      if (!mounted) return;
      HapticFeedback.mediumImpact();
      setState(() {
        _busy = false;
        _status = _FreeScanStatus.success;
        _lookup = result;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      HapticFeedback.heavyImpact();
      setState(() {
        _busy = false;
        _status = _FreeScanStatus.error;
        _error = e.message;
      });
    }
  }

  void _resetScan() {
    setState(() {
      _status = _FreeScanStatus.idle;
      _error = null;
      _successMessage = null;
      _lookup = null;
    });
  }

  void _cancelMove() {
    setState(() {
      _pendingMove = null;
      _status = _FreeScanStatus.idle;
      _error = null;
      _successMessage = null;
    });
  }

  Future<void> _manualEntry() async {
    final controller = TextEditingController();
    final isMove = _pendingMove != null;
    final qr = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: Text(isMove ? 'QR цільової полиці' : 'Ввести QR-код вручну'),
        content: TextField(
          controller: controller,
          autofocus: true,
          decoration: InputDecoration(
            labelText: isMove ? 'QR-код полиці' : 'QR полиці або LPN',
            hintText: isMove ? 'R1-2' : 'R1-1 або LPN-0000001',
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
    if (qr != null && qr.trim().isNotEmpty) {
      await _handleQr(qr);
    }
  }

  Future<void> _startMoveItem(ShelfLookup shelf, ShelfStockItem item) async {
    String qty = item.quantity;
    final parsed = double.tryParse(item.quantity) ?? 0;
    if (parsed > 1) {
      final controller = TextEditingController(text: item.quantity);
      final chosen = await showDialog<String>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: Text('Перенести: ${item.productName}'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                'Доступно на полиці ${shelf.rackCode} · ${shelf.shelfCode}: '
                '${item.quantity} ${item.unitOfMeasure}',
                style: const TextStyle(fontSize: 13, color: AppColors.muted),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: controller,
                autofocus: true,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(labelText: 'Кількість для перенесення'),
                onSubmitted: (v) => Navigator.of(dialogContext).pop(v),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(),
              child: const Text('Скасувати'),
            ),
            FilledButton(
              onPressed: () => Navigator.of(dialogContext).pop(controller.text),
              child: const Text('Далі'),
            ),
          ],
        ),
      );
      if (chosen == null || chosen.trim().isEmpty) return;
      qty = chosen.trim();
    }

    if (!mounted) return;
    setState(() {
      _pendingMove = _PendingMove(
        label: '${item.productName} ($qty)',
        fromShelfLabel: '${shelf.rackCode} · ${shelf.shelfCode}',
        quantity: qty,
        fromShelfId: shelf.shelfId,
        productId: item.productId,
        packageType: item.packageType,
      );
      _lookup = null;
      _status = _FreeScanStatus.idle;
      _error = null;
      _successMessage = null;
    });
  }

  void _startMoveLpn({
    required int lpnId,
    required String qr,
    required String productName,
    required String quantity,
    required String fromShelfLabel,
  }) {
    setState(() {
      _pendingMove = _PendingMove(
        label: '$qr · $productName ($quantity)',
        fromShelfLabel: fromShelfLabel,
        quantity: quantity,
        lpnContainerId: lpnId,
      );
      _lookup = null;
      _status = _FreeScanStatus.idle;
      _error = null;
      _successMessage = null;
    });
  }

  void _openTask(int taskId) {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => TaskDetailScreen(
          repository: widget.repository,
          taskId: taskId,
        ),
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
            child: _buildCameraArea(),
          ),
        ),
        _buildBottomPanel(),
      ],
    );
  }

  Widget _buildCameraArea() {
    final camera = _camera;
    return Stack(
      fit: StackFit.expand,
      children: [
        if (camera != null)
          MobileScanner(
            controller: camera,
            onDetect: _onDetect,
            errorBuilder: (context, error) => Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Text(
                  'Камера недоступна: ${error.errorCode.name}. Введіть код вручну.',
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
    final frameColor = switch (_status) {
      _FreeScanStatus.idle => _frameIdle,
      _FreeScanStatus.success => _frameSuccess,
      _FreeScanStatus.error => _frameError,
    };
    final move = _pendingMove;
    final pillText = move != null
        ? 'Перенесення: ${move.fromShelfLabel} → нова полиця'
        : 'Огляд полиці або LPN';
    final hint = move != null
        ? 'Наведіть камеру на QR-код цільової полиці'
        : 'Наведіть камеру на QR-код полиці або LPN';

    return Column(
      children: [
        SafeArea(
          bottom: false,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            child: Row(
              children: [
                if (move != null)
                  _CircleAction(
                    icon: Icons.close,
                    onTap: _cancelMove,
                  )
                else
                  const SizedBox(width: 40),
                Expanded(
                  child: Center(
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 14,
                        vertical: 7,
                      ),
                      decoration: BoxDecoration(
                        color: Colors.black.withValues(alpha: 0.4),
                        borderRadius: BorderRadius.circular(999),
                      ),
                      child: Text(
                        pillText,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          color: _frameIdle,
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                  ),
                ),
                _CircleAction(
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
              width: 220,
              height: 220,
              child: CustomPaint(
                painter: QrFramePainter(color: frameColor),
                child: _busy
                    ? const Center(
                        child: CircularProgressIndicator(color: _frameIdle),
                      )
                    : _status == _FreeScanStatus.idle
                        ? Center(
                            child: Container(
                              width: 170,
                              height: 2,
                              color: _frameIdle.withValues(alpha: 0.8),
                            ),
                          )
                        : Center(
                            child: Container(
                              width: 58,
                              height: 58,
                              decoration: BoxDecoration(
                                shape: BoxShape.circle,
                                color: _status == _FreeScanStatus.success
                                    ? _frameSuccess
                                    : _frameError,
                              ),
                              child: Icon(
                                _status == _FreeScanStatus.success
                                    ? Icons.check
                                    : Icons.close,
                                color: Colors.white,
                                size: 30,
                              ),
                            ),
                          ),
              ),
            ),
          ),
        ),
        Padding(
          padding: const EdgeInsets.only(bottom: 16),
          child: Text(
            hint,
            textAlign: TextAlign.center,
            style: TextStyle(
              color: _frameIdle.withValues(alpha: 0.85),
              fontSize: 13,
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildBottomPanel() {
    return Container(
      width: double.infinity,
      constraints: const BoxConstraints(maxHeight: 360),
      decoration: const BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(16, 14, 16, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          mainAxisSize: MainAxisSize.min,
          children: [
            if (_error != null) ...[
              _StatusBox(
                text: _error!,
                color: AppColors.danger,
                bg: AppColors.danger.withValues(alpha: 0.1),
              ),
              const SizedBox(height: 10),
              FilledButton(
                onPressed: _resetScan,
                child: const Text('Сканувати ще раз'),
              ),
            ] else if (_successMessage != null) ...[
              _StatusBox(
                text: 'Переміщено: $_successMessage',
                color: AppColors.success,
                bg: AppColors.successSoft,
              ),
              const SizedBox(height: 10),
              FilledButton(
                onPressed: _resetScan,
                child: const Text('Сканувати наступний QR'),
              ),
            ] else if (_lookup?.shelf != null) ...[
              _buildShelfCard(_lookup!.shelf!),
            ] else if (_lookup?.lpn != null) ...[
              _buildLpnCard(_lookup!.lpn!),
            ] else if (_pendingMove != null) ...[
              Text(
                'Перенесення: ${_pendingMove!.label}',
                style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 4),
              Text(
                'З полиці ${_pendingMove!.fromShelfLabel}. '
                'Відскануйте QR-код полиці, куди потрібно перемістити товар.',
                style: const TextStyle(fontSize: 13, color: AppColors.muted),
              ),
              const SizedBox(height: 12),
              Row(
                children: [
                  Expanded(
                    child: OutlinedButton(
                      onPressed: _cancelMove,
                      child: const Text('Скасувати'),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: FilledButton.icon(
                      onPressed: _busy ? null : _manualEntry,
                      icon: const Icon(Icons.keyboard, size: 18),
                      label: const Text('Ввести QR'),
                    ),
                  ),
                ],
              ),
            ] else ...[
              const Text(
                'Вільний сканер складу',
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 4),
              const Text(
                'Відскануйте QR полиці, щоб побачити залишки та перенести товар, '
                'або QR LPN-контейнера.',
                style: TextStyle(fontSize: 13, color: AppColors.muted),
              ),
              const SizedBox(height: 12),
              OutlinedButton.icon(
                onPressed: _busy ? null : _manualEntry,
                icon: const Icon(Icons.keyboard, size: 18),
                label: const Text('Ввести QR вручну'),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildShelfCard(ShelfLookup shelf) {
    final isActive = shelf.status == 'active';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                'Полиця ${shelf.rackCode} · ${shelf.shelfCode}',
                style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
              ),
            ),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
              decoration: BoxDecoration(
                color: isActive
                    ? AppColors.successSoft
                    : AppColors.danger.withValues(alpha: 0.1),
                borderRadius: BorderRadius.circular(999),
              ),
              child: Text(
                isActive ? 'Активна' : 'Неактивна',
                style: TextStyle(
                  fontSize: 11,
                  fontWeight: FontWeight.w600,
                  color: isActive ? AppColors.success : AppColors.danger,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 6),
        Text(
          'Обʼєм: ${shelf.volumeFillPercent.toStringAsFixed(1)}% '
          '(${shelf.usedVolumeM3}/${shelf.totalVolumeM3} м³) · '
          'Вага: ${shelf.weightFillPercent.toStringAsFixed(1)}% '
          '(${shelf.usedWeightKg}/${shelf.maxWeightKg} кг)',
          style: const TextStyle(fontSize: 12, color: AppColors.muted),
        ),
        const SizedBox(height: 10),
        if (shelf.items.isEmpty && shelf.lpns.isEmpty)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 8),
            child: Text(
              'На цій полиці зараз порожньо.',
              style: TextStyle(color: AppColors.muted, fontSize: 13),
            ),
          ),
        for (final lpn in shelf.lpns)
          _ShelfRowTile(
            title: '${lpn.qr} · ${lpn.productName}',
            subtitle: '${lpn.quantity} од. · ${lpn.packageType}',
            onMove: () => _startMoveLpn(
              lpnId: lpn.id,
              qr: lpn.qr,
              productName: lpn.productName,
              quantity: lpn.quantity,
              fromShelfLabel: '${shelf.rackCode} · ${shelf.shelfCode}',
            ),
          ),
        for (final item in shelf.items)
          _ShelfRowTile(
            title: item.productName,
            subtitle:
                '${item.skuCode} · ${item.quantity} ${item.unitOfMeasure}'
                '${item.packageType.isNotEmpty ? ' · ${item.packageType}' : ''}',
            onMove: () => _startMoveItem(shelf, item),
          ),
        const SizedBox(height: 10),
        OutlinedButton(
          onPressed: _resetScan,
          child: const Text('Сканувати інший QR'),
        ),
      ],
    );
  }

  Widget _buildLpnCard(LpnLookup lpn) {
    final location = lpn.shelfCode != null
        ? '${lpn.rackCode ?? ''} · ${lpn.shelfCode}'
        : 'Ще не розміщено на полиці';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          lpn.qr,
          style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
        ),
        const SizedBox(height: 4),
        Text(
          '${lpn.productName} · ${lpn.quantity} ${lpn.unitOfMeasure}',
          style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
        ),
        const SizedBox(height: 4),
        Text(
          'Статус: ${lpn.status.name} · Полиця: $location',
          style: const TextStyle(fontSize: 12, color: AppColors.muted),
        ),
        const SizedBox(height: 12),
        if (lpn.status == LpnStatus.stored && lpn.shelfId != null) ...[
          FilledButton.icon(
            onPressed: () => _startMoveLpn(
              lpnId: lpn.id,
              qr: lpn.qr,
              productName: lpn.productName,
              quantity: lpn.quantity,
              fromShelfLabel: location,
            ),
            icon: const Icon(Icons.swap_horiz, size: 18),
            label: const Text('Перемістити на іншу полицю'),
          ),
          const SizedBox(height: 8),
        ] else if (lpn.taskId != null) ...[
          FilledButton.icon(
            onPressed: () => _openTask(lpn.taskId!),
            icon: const Icon(Icons.assignment_outlined, size: 18),
            label: Text('Відкрити завдання #${lpn.taskId}'),
          ),
          const SizedBox(height: 8),
        ],
        OutlinedButton(
          onPressed: _resetScan,
          child: const Text('Сканувати інший QR'),
        ),
      ],
    );
  }
}

class _ShelfRowTile extends StatelessWidget {
  const _ShelfRowTile({
    required this.title,
    required this.subtitle,
    required this.onMove,
  });

  final String title;
  final String subtitle;
  final VoidCallback onMove;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 6),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: AppColors.background,
        border: Border.all(color: AppColors.border),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
                ),
                Text(
                  subtitle,
                  style: const TextStyle(fontSize: 12, color: AppColors.muted),
                ),
              ],
            ),
          ),
          TextButton(
            onPressed: onMove,
            child: const Text('Перенести'),
          ),
        ],
      ),
    );
  }
}

class _StatusBox extends StatelessWidget {
  const _StatusBox({required this.text, required this.color, required this.bg});

  final String text;
  final Color color;
  final Color bg;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: bg,
        border: Border.all(color: color),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Text(
        text,
        style: TextStyle(color: color, fontSize: 13, fontWeight: FontWeight.w600),
      ),
    );
  }
}

class _CircleAction extends StatelessWidget {
  const _CircleAction({required this.icon, required this.onTap});

  final IconData icon;
  final VoidCallback onTap;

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

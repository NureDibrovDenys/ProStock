import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import '../../core/api_exception.dart';
import '../../core/theme.dart';
import '../shelves/shelf_contents.dart';
import '../shelves/shelf_contents_screen.dart';
import 'pick_quantity.dart';
import 'qr_scan_screen.dart';
import 'task_models.dart';
import 'tasks_repository.dart';

/// Деталі завдання: поточний крок, список полиць стелажа, сканування
/// LPN і QR полиці, підтвердження кроку та звіт про проблему — за макетом.
class TaskDetailScreen extends StatefulWidget {
  const TaskDetailScreen({
    super.key,
    required this.repository,
    required this.taskId,
    this.shelves,
  });

  final TasksApi repository;
  final int taskId;

  /// Для перегляду вмісту полиці зі списку стелажа; null - полиці не клікаються.
  final ShelvesApi? shelves;

  @override
  State<TaskDetailScreen> createState() => _TaskDetailScreenState();
}

class _TaskDetailScreenState extends State<TaskDetailScreen> {
  WarehouseTask? _task;
  String? _error;
  bool _busy = false;

  ScanResult? _scan;
  String? _scanError;
  int _mismatches = 0;
  String? _problem;

  List<ShelfInfo> _shelves = const [];
  String? _shelvesRack;

  /// Фактично відібрана кількість на кроці відбору.
  TextEditingController? _quantity;
  int? _quantityStepId;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _quantity?.dispose();
    super.dispose();
  }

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

  Future<void> _completeStep(WarehouseTask task, WarehouseTaskStep step) async {
    String? actual;
    if (task.isPicking) {
      final text = _quantityFor(step).text;
      if (validatePickQuantity(text, step.plannedQuantity) != null) return;
      actual = normalizeQuantity(text);
    }
    await _run(
      () => widget.repository.completeStep(task.id, step.id, actualQuantity: actual),
    );
  }

  /// Завдання ще не взяли в роботу: спершу «Взяти в роботу», потім скани.
  bool _awaitingStart(WarehouseTask task) =>
      task.status == TaskStatus.queued || task.status == TaskStatus.assigned;

  Future<void> _load() async {
    setState(() => _error = null);
    try {
      final task = await widget.repository.task(widget.taskId);
      if (!mounted) return;
      setState(() {
        _task = task;
        _scan = null;
        _scanError = null;
      });
      _loadShelves(task);
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
    }
  }

  /// Полиці стелажа поточного кроку (перечитуємо, коли змінюється стелаж).
  Future<void> _loadShelves(WarehouseTask task) async {
    final rack = task.currentStep?.targetRackCode;
    if (rack == _shelvesRack) return;
    _shelvesRack = rack;
    try {
      final shelves = rack != null && task.warehouseId > 0
          ? await widget.repository.rackShelves(task.warehouseId, rack)
          : const <ShelfInfo>[];
      if (!mounted) return;
      setState(() => _shelves = shelves);
    } on ApiException {
      if (!mounted) return;
      setState(() => _shelves = const []);
    }
  }

  Future<void> _run(Future<WarehouseTask> Function() action) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final task = await action();
      if (!mounted) return;
      setState(() {
        _task = task;
        _scan = null;
        _scanError = null;
      });
      _loadShelves(task);
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// Сканування в поточній фазі кроку: спершу LPN, потім QR полиці.
  Future<void> _scanQr(WarehouseTask task, WarehouseTaskStep step) async {
    final isLpn = step.phase == StepPhase.lpn;
    final title = isLpn ? 'Сканування LPN' : 'Сканування полиці';
    final String? qr;
    if (!kIsWeb && (Platform.isAndroid || Platform.isIOS)) {
      qr = await Navigator.of(context).push<String>(
        MaterialPageRoute<String>(
          fullscreenDialog: true,
          builder: (_) => QrScanScreen(title: title),
        ),
      );
    } else {
      qr = await _manualQrDialog(isLpn: isLpn, hint: isLpn ? step.lpnQr : step.targetShelfCode);
    }

    final value = qr?.trim() ?? '';
    if (value.isEmpty || !mounted) return;

    setState(() {
      _busy = true;
      _scan = null;
      _scanError = null;
    });
    try {
      if (task.isPicking) {
        // Відбір: полицю й LPN перевіряє один ендпоінт, спершу полиця.
        final result = await widget.repository.scan(task.id, step.id, value);
        if (!mounted) return;
        setState(() {
          _task = task.withStep(
            isLpn
                ? step.copyWith(lpnAcceptedAt: DateTime.now())
                : step.copyWith(shelfConfirmedAt: DateTime.now()),
          );
          if (!isLpn) _scan = result;
        });
      } else if (isLpn) {
        final result = await widget.repository.acceptLpn(task.id, step.id, value);
        if (!mounted) return;
        setState(() {
          _task = task.withStep(
            step.copyWith(lpnAcceptedAt: result.acceptedAt, lpnStatus: result.lpnStatus),
          );
        });
      } else {
        final result = await widget.repository.scan(task.id, step.id, value);
        if (!mounted) return;
        setState(() {
          _task = task.withStep(step.copyWith(shelfConfirmedAt: DateTime.now()));
          _scan = result;
        });
      }
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _scanError = e.message;
        _mismatches++;
      });
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<String?> _manualQrDialog({required bool isLpn, String? hint}) async {
    final controller = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: Text(isLpn ? 'Сканування LPN' : 'Сканування полиці'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              isLpn
                  ? 'Наведіть камеру на етикетку контейнера або введіть LPN вручну.'
                  : 'Наведіть камеру на QR-код полиці або введіть його вручну.',
            ),
            const SizedBox(height: 12),
            TextField(
              controller: controller,
              autofocus: true,
              decoration: InputDecoration(
                labelText: isLpn ? 'LPN контейнера' : 'QR-код полиці',
                hintText: hint,
              ),
              onSubmitted: (value) => Navigator.of(dialogContext).pop(value),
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
            child: const Text('Перевірити'),
          ),
        ],
      ),
    );
  }

  Future<void> _reportProblem() async {
    final option = await showModalBottomSheet<String>(
      context: context,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
      builder: (sheetContext) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const SizedBox(height: 16),
            const Padding(
              padding: EdgeInsets.symmetric(horizontal: 16),
              child: Text(
                'Що сталося?',
                style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700),
              ),
            ),
            const SizedBox(height: 8),
            for (final label in const [
              'Полиця зайнята',
              'Товар пошкоджено',
              'QR-код не читається',
              'Інша проблема',
            ])
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 4, 16, 4),
                child: OutlinedButton(
                  onPressed: () => Navigator.of(sheetContext).pop(label),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size.fromHeight(48),
                    side: const BorderSide(color: AppColors.border),
                    foregroundColor: AppColors.text,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                  ),
                  child: Align(
                    alignment: Alignment.centerLeft,
                    child: Text(label),
                  ),
                ),
              ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 4, 16, 12),
              child: OutlinedButton.icon(
                onPressed: () => Navigator.of(sheetContext).pop(),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size.fromHeight(48),
                  side: const BorderSide(color: AppColors.border),
                  foregroundColor: AppColors.muted,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(10),
                  ),
                ),
                icon: const Icon(Icons.close, size: 18),
                label: const Text('Скасувати'),
              ),
            ),
          ],
        ),
      ),
    );
    if (option != null && mounted) {
      setState(() => _problem = option);
    }
  }

  @override
  Widget build(BuildContext context) {
    final task = _task;

    if (task == null) {
      return Scaffold(
        appBar: AppBar(
          title: const Text('Завдання'),
          backgroundColor: AppColors.primary,
          foregroundColor: AppColors.onPrimary,
        ),
        body: _error != null
            ? Center(
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Text(
                    _error!,
                    textAlign: TextAlign.center,
                    style: const TextStyle(color: AppColors.danger),
                  ),
                ),
              )
            : const Center(child: CircularProgressIndicator()),
      );
    }

    if (task.status == TaskStatus.completed) {
      return _CompletedView(
        task: task,
        mismatches: _mismatches,
        onDone: () => Navigator.of(context).pop(),
      );
    }

    final steps = task.steps;
    final current = task.currentStep;
    final stepNumber = current == null
        ? steps.length
        : steps.indexOf(current) + 1;

    return Scaffold(
      body: Column(
        children: [
          _DetailHeader(
            task: task,
            stepNumber: stepNumber,
            onBack: () => Navigator.of(context).pop(),
          ),
          Expanded(
            child: ListView(
              padding: const EdgeInsets.all(16),
              children: [
                if (_error != null) ...[
                  _Banner(text: _error!, tone: _BannerTone.error),
                  const SizedBox(height: 12),
                ],
                if (_awaitingStart(task)) ...[
                  FilledButton.icon(
                    onPressed: _busy
                        ? null
                        : () => _run(() => widget.repository.start(task.id)),
                    icon: const Icon(Icons.play_arrow),
                    label: const Text('Взяти в роботу'),
                  ),
                  const SizedBox(height: 16),
                ],
                if (current != null) _CurrentStepCard(step: current),
                if (_shelves.isNotEmpty && current != null) ...[
                  const SizedBox(height: 12),
                  _ShelfListCard(
                    shelves: _shelves,
                    targetShelfId: current.targetShelfId,
                    confirmed: current.shelfConfirmedAt != null,
                    onTapShelf: widget.shelves == null || current.targetRackCode == null
                        ? null
                        : (shelf) => openShelf(
                              context,
                              widget.shelves!,
                              warehouseId: task.warehouseId,
                              rackCode: current.targetRackCode!,
                              shelfId: shelf.id,
                            ),
                  ),
                ],
                if (_scan != null) ...[
                  const SizedBox(height: 12),
                  const Text(
                    'Підтвердження скануванням',
                    style: TextStyle(fontWeight: FontWeight.w700),
                  ),
                  const SizedBox(height: 6),
                  _Banner(
                    text:
                        'Полиця ${shelfLocation(_scan!.rackCode, _scan!.shelfCode)} підтверджена',
                    tone: _BannerTone.success,
                  ),
                ],
                if (_scanError != null) ...[
                  const SizedBox(height: 12),
                  _Banner(text: _scanError!, tone: _BannerTone.error),
                ],
                if (_problem != null) ...[
                  const SizedBox(height: 12),
                  _Banner(
                    text: 'Проблема: $_problem. Повідомте менеджера складу.',
                    tone: _BannerTone.warning,
                  ),
                ],
                const SizedBox(height: 16),
                // Сканувати й підтверджувати можна лише взяте в роботу завдання,
                // щоб випадковий скан не закріпив його за комірником.
                if (current != null && !_awaitingStart(task)) ...[
                  if (current.phase == StepPhase.lpn ||
                      current.phase == StepPhase.shelf) ...[
                    FilledButton.icon(
                      onPressed: _busy ? null : () => _scanQr(task, current),
                      icon: const Icon(Icons.photo_camera),
                      label: Text(
                        current.phase == StepPhase.lpn
                            ? 'Сканувати LPN'
                            : 'Сканувати полицю',
                      ),
                    ),
                    const SizedBox(height: 8),
                  ],
                  if (task.isPicking && current.phase == StepPhase.confirm) ...[
                    PickQuantityField(
                      controller: _quantityFor(current),
                      plannedQuantity: current.plannedQuantity,
                      enabled: !_busy,
                      onChanged: (_) => setState(() {}),
                    ),
                    const SizedBox(height: 12),
                  ],
                  FilledButton.icon(
                    onPressed: _busy ||
                            current.phase != StepPhase.confirm ||
                            (task.isPicking &&
                                validatePickQuantity(
                                      _quantityFor(current).text,
                                      current.plannedQuantity,
                                    ) !=
                                    null)
                        ? null
                        : () => _completeStep(task, current),
                    style: FilledButton.styleFrom(
                      backgroundColor: AppColors.success,
                      disabledBackgroundColor: AppColors.border,
                      disabledForegroundColor: AppColors.muted,
                    ),
                    icon: const Icon(Icons.check),
                    label: Text(task.isPicking ? 'Підтвердити відбір' : 'Підтвердити крок'),
                  ),
                  const SizedBox(height: 8),
                  OutlinedButton.icon(
                    onPressed: _reportProblem,
                    style: OutlinedButton.styleFrom(
                      foregroundColor: AppColors.danger,
                      side: const BorderSide(color: AppColors.danger),
                      minimumSize: const Size.fromHeight(52),
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(8),
                      ),
                    ),
                    icon: const Icon(Icons.warning_amber),
                    label: const Text('Проблема з кроком'),
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// Оливкова шапка з назвою, номером кроку і сегментним прогресом.
class _DetailHeader extends StatelessWidget {
  const _DetailHeader({
    required this.task,
    required this.stepNumber,
    required this.onBack,
  });

  final WarehouseTask task;
  final int stepNumber;
  final VoidCallback onBack;

  @override
  Widget build(BuildContext context) {
    final steps = task.steps;
    final current = task.currentStep;

    return Container(
      width: double.infinity,
      color: AppColors.primary,
      child: SafeArea(
        bottom: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(8, 8, 16, 16),
          child: Column(
            children: [
              Row(
                children: [
                  IconButton(
                    onPressed: onBack,
                    icon: const Icon(Icons.arrow_back),
                    color: AppColors.onPrimary,
                  ),
                  Expanded(
                    child: Text(
                      'Завдання #${task.id}',
                      style: const TextStyle(
                        color: AppColors.onPrimary,
                        fontSize: 18,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 5,
                    ),
                    decoration: BoxDecoration(
                      color: AppColors.onPrimary.withValues(alpha: 0.2),
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text(
                      'Крок $stepNumber з ${steps.length}',
                      style: const TextStyle(
                        color: AppColors.onPrimary,
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8),
                child: Row(
                  children: [
                    for (var i = 0; i < steps.length; i++) ...[
                      Expanded(
                        child: Container(
                          height: 5,
                          decoration: BoxDecoration(
                            color: !steps[i].isPending
                                ? AppColors.onPrimary
                                : steps[i].id == current?.id
                                    ? AppColors.warningChip
                                    : AppColors.onPrimary
                                        .withValues(alpha: 0.3),
                            borderRadius: BorderRadius.circular(999),
                          ),
                        ),
                      ),
                      if (i < steps.length - 1) const SizedBox(width: 4),
                    ],
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Картка поточного кроку: звідки/куди, товар і кількість.
class _CurrentStepCard extends StatelessWidget {
  const _CurrentStepCard({required this.step});

  final WarehouseTaskStep step;

  @override
  Widget build(BuildContext context) {
    final targetShelf = step.targetShelfCode;
    final shelfCode = targetShelf == null ? '—' : shelfLocation(step.targetRackCode, targetShelf);
    final lpnQr = step.lpnQr;
    final quantity = formatQuantity(step.plannedQuantity);
    final title = step.isPicking
        ? lpnQr != null
            ? 'Візьміть $quantity од. з контейнера $lpnQr на полиці $shelfCode'
            : 'Візьміть $quantity од. ${step.productName} з полиці $shelfCode'
        : lpnQr != null
            ? 'Перенесіть контейнер $lpnQr на полицю $shelfCode'
            : 'Розмістіть ${step.productName} на полицю $shelfCode';
    final shelfBox = _PlaceBox(
      label: step.isPicking ? 'ЗВІДКИ' : 'КУДИ',
      value: step.targetShelfQr ?? shelfCode,
      color: AppColors.warningChip.withValues(alpha: 0.25),
      textColor: AppColors.warningChipText,
      borderColor: AppColors.warning,
    );
    final zoneBox = _PlaceBox(
      label: step.isPicking ? 'КУДИ' : 'ЗВІДКИ',
      value: step.isPicking ? 'Зона відвантаження' : 'Зона приймання',
      color: AppColors.background,
      textColor: AppColors.text,
    );
    final lpnCheck = _ScanCheck(
      done: step.lpnAcceptedAt != null,
      label: '${step.isPicking ? 2 : 1}. LPN ${lpnQr ?? ''}',
      doneLabel: step.isPicking ? 'Контейнер знайдено' : 'LPN прийнято',
    );
    final shelfCheck = _ScanCheck(
      done: step.shelfConfirmedAt != null,
      label: '${step.hasLpn ? (step.isPicking ? '1. ' : '2. ') : ''}Полиця $shelfCode',
      doneLabel: 'Полицю підтверджено скануванням',
    );

    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: AppColors.surface,
        border: Border.all(color: AppColors.border),
        borderRadius: BorderRadius.circular(16),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Row(
            children: [
              Icon(Icons.touch_app_outlined, size: 14, color: AppColors.muted),
              SizedBox(width: 6),
              Text(
                'ПОТОЧНИЙ КРОК',
                style: TextStyle(
                  color: AppColors.muted,
                  fontSize: 11,
                  fontWeight: FontWeight.w600,
                  letterSpacing: 1,
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Text(
            title,
            style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 12),
          Row(
            children: [
              Expanded(child: step.isPicking ? shelfBox : zoneBox),
              const Padding(
                padding: EdgeInsets.symmetric(horizontal: 8),
                child: Icon(Icons.arrow_forward, size: 18, color: AppColors.muted),
              ),
              Expanded(child: step.isPicking ? zoneBox : shelfBox),
            ],
          ),
          const SizedBox(height: 12),
          Text(
            '${step.productName} · ${step.skuCode}',
            style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
          ),
          const SizedBox(height: 2),
          Text(
            '$quantity од.${step.packageType.isNotEmpty ? ' · ${step.packageType}' : ''}',
            style: const TextStyle(color: AppColors.muted, fontSize: 12),
          ),
          const SizedBox(height: 10),
          if (step.isPicking) ...[
            shelfCheck,
            if (step.hasLpn) lpnCheck,
          ] else ...[
            if (step.hasLpn) lpnCheck,
            shelfCheck,
          ],
        ],
      ),
    );
  }
}

/// Рядок «що відскановано» в картці кроку.
class _ScanCheck extends StatelessWidget {
  const _ScanCheck({
    required this.done,
    required this.label,
    required this.doneLabel,
  });

  final bool done;
  final String label;
  final String doneLabel;

  @override
  Widget build(BuildContext context) {
    final color = done ? AppColors.success : AppColors.muted;
    return Padding(
      padding: const EdgeInsets.only(top: 4),
      child: Row(
        children: [
          Icon(
            done ? Icons.check_circle : Icons.radio_button_unchecked,
            size: 16,
            color: color,
          ),
          const SizedBox(width: 6),
          Expanded(
            child: Text(
              done ? doneLabel : label,
              style: TextStyle(color: color, fontSize: 12),
            ),
          ),
        ],
      ),
    );
  }
}

class _PlaceBox extends StatelessWidget {
  const _PlaceBox({
    required this.label,
    required this.value,
    required this.color,
    required this.textColor,
    this.borderColor,
  });

  final String label;
  final String value;
  final Color color;
  final Color textColor;
  final Color? borderColor;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: color,
        borderRadius: BorderRadius.circular(8),
        border: borderColor != null ? Border.all(color: borderColor!) : null,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            label,
            style: TextStyle(
              color: textColor.withValues(alpha: 0.7),
              fontSize: 10,
              fontWeight: FontWeight.w600,
              letterSpacing: 1,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            value,
            style: TextStyle(
              color: textColor,
              fontSize: 13,
              fontWeight: FontWeight.w600,
            ),
          ),
        ],
      ),
    );
  }
}

/// Список полиць стелажа з заповненістю; ціль виділена.
class _ShelfListCard extends StatelessWidget {
  const _ShelfListCard({
    required this.shelves,
    required this.targetShelfId,
    required this.confirmed,
    this.onTapShelf,
  });

  final List<ShelfInfo> shelves;
  final int? targetShelfId;
  final bool confirmed;

  /// Тап по полиці відкриває її вміст.
  final ValueChanged<ShelfInfo>? onTapShelf;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(8),
      decoration: BoxDecoration(
        color: AppColors.surface,
        border: Border.all(color: AppColors.border),
        borderRadius: BorderRadius.circular(16),
      ),
      child: Column(
        children: [
          for (final shelf in shelves)
            _ShelfRow(
              shelf: shelf,
              isTarget: shelf.id == targetShelfId,
              confirmed: confirmed && shelf.id == targetShelfId,
              onTap: onTapShelf == null ? null : () => onTapShelf!(shelf),
            ),
        ],
      ),
    );
  }
}

class _ShelfRow extends StatelessWidget {
  const _ShelfRow({
    required this.shelf,
    required this.isTarget,
    required this.confirmed,
    this.onTap,
  });

  final ShelfInfo shelf;
  final bool isTarget;
  final bool confirmed;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final color = confirmed
        ? AppColors.success
        : isTarget
            ? AppColors.warning
            : AppColors.border;
    final icon = confirmed
        ? Icons.check_circle_outline
        : isTarget
            ? Icons.location_on_outlined
            : shelf.isOccupied
                ? Icons.lock_outline
                : Icons.add;
    final iconColor = confirmed
        ? AppColors.success
        : isTarget
            ? AppColors.warning
            : shelf.isOccupied
                ? AppColors.muted
                : const Color(0xFF1D4ED8);
    final status = confirmed
        ? 'ціль · підтверджено'
        : isTarget
            ? 'ціль'
            : shelf.isOccupied
                ? 'зайнята'
                : 'вільна';

    final row = Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: color,
          width: isTarget || confirmed ? 1.5 : 1,
        ),
      ),
      child: Row(
        children: [
          Icon(icon, size: 16, color: iconColor),
          const SizedBox(width: 8),
          Text(
            shelf.code,
            style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13),
          ),
          const SizedBox(width: 6),
          Expanded(
            child: Text(
              status,
              style: TextStyle(
                color: confirmed ? AppColors.success : AppColors.muted,
                fontSize: 11,
              ),
              overflow: TextOverflow.ellipsis,
            ),
          ),
          if (isTarget) ...[
            SizedBox(
              width: 48,
              child: ClipRRect(
                borderRadius: BorderRadius.circular(4),
                child: LinearProgressIndicator(
                  value: shelf.fillPercent / 100,
                  minHeight: 5,
                  color: confirmed ? AppColors.success : AppColors.primary,
                  backgroundColor: AppColors.border,
                ),
              ),
            ),
            const SizedBox(width: 8),
          ],
          Text(
            '${shelf.fillPercent.round()}%',
            style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
          ),
          if (onTap != null) ...[
            const SizedBox(width: 2),
            const Icon(Icons.chevron_right, size: 18, color: AppColors.muted),
          ],
        ],
      ),
    );

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: onTap == null
          ? row
          : Material(
              color: Colors.transparent,
              child: InkWell(
                onTap: onTap,
                borderRadius: BorderRadius.circular(10),
                child: Semantics(
                  button: true,
                  label: 'Вміст полиці ${shelf.code}',
                  child: row,
                ),
              ),
            ),
    );
  }
}

/// Екран завершеного завдання: статистика і повернення до черги.
class _CompletedView extends StatelessWidget {
  const _CompletedView({
    required this.task,
    required this.mismatches,
    required this.onDone,
  });

  final WarehouseTask task;
  final int mismatches;
  final VoidCallback onDone;

  String get _duration {
    final started = task.startedAt;
    final completed = task.completedAt;
    if (started == null || completed == null) return '—';
    final minutes = completed.difference(started).inMinutes;
    return '$minutes хв';
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            children: [
              const Spacer(),
              Container(
                width: 96,
                height: 96,
                decoration: const BoxDecoration(
                  shape: BoxShape.circle,
                  color: AppColors.success,
                ),
                child: const Icon(Icons.check, color: Colors.white, size: 48),
              ),
              const SizedBox(height: 20),
              const Text(
                'Завдання виконано',
                style: TextStyle(fontSize: 22, fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 6),
              Text(
                'Завдання #${task.id} · ${task.type.label} · ${task.invoiceNumber}',
                textAlign: TextAlign.center,
                style: const TextStyle(color: AppColors.muted),
              ),
              const SizedBox(height: 24),
              Row(
                children: [
                  _StatCard(
                    value: '${task.steps.length}/${task.steps.length}',
                    label: 'кроків',
                  ),
                  const SizedBox(width: 8),
                  _StatCard(value: _duration, label: 'час'),
                  const SizedBox(width: 8),
                  _StatCard(value: '$mismatches', label: 'розбіжностей'),
                ],
              ),
              if (task.shortageSteps.isNotEmpty) ...[
                const SizedBox(height: 16),
                _Banner(
                  text: 'Відібрано не все: нестача в '
                      '${task.shortageSteps.length} з ${task.steps.length} кроків. '
                      'Нестачу списано із залишку; повідомте менеджера складу.',
                  tone: _BannerTone.warning,
                ),
              ],
              const Spacer(),
              FilledButton.icon(
                onPressed: onDone,
                icon: const Icon(Icons.assignment_outlined),
                label: const Text('До завдань'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _StatCard extends StatelessWidget {
  const _StatCard({required this.value, required this.label});

  final String value;
  final String label;

  @override
  Widget build(BuildContext context) {
    return Expanded(
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 14),
        decoration: BoxDecoration(
          color: AppColors.surface,
          border: Border.all(color: AppColors.border),
          borderRadius: BorderRadius.circular(12),
        ),
        child: Column(
          children: [
            Text(
              value,
              style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 2),
            Text(
              label,
              style: const TextStyle(color: AppColors.muted, fontSize: 12),
            ),
          ],
        ),
      ),
    );
  }
}

enum _BannerTone { success, error, warning }

class _Banner extends StatelessWidget {
  const _Banner({required this.text, required this.tone});

  final String text;
  final _BannerTone tone;

  @override
  Widget build(BuildContext context) {
    final color = switch (tone) {
      _BannerTone.success => AppColors.success,
      _BannerTone.error => AppColors.danger,
      _BannerTone.warning => AppColors.warningChipText,
    };
    final background = switch (tone) {
      _BannerTone.success => AppColors.successSoft,
      _BannerTone.error => AppColors.danger.withValues(alpha: 0.06),
      _BannerTone.warning => AppColors.warningChip.withValues(alpha: 0.25),
    };
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: background,
        border: Border.all(color: color.withValues(alpha: 0.4)),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        children: [
          Icon(
            switch (tone) {
              _BannerTone.success => Icons.check_circle_outline,
              _BannerTone.error => Icons.error_outline,
              _BannerTone.warning => Icons.warning_amber,
            },
            color: color,
            size: 18,
          ),
          const SizedBox(width: 8),
          Expanded(child: Text(text, style: TextStyle(color: color))),
        ],
      ),
    );
  }
}

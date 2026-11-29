import 'package:flutter/material.dart';

import '../../core/api_exception.dart';
import '../../core/theme.dart';
import 'task_models.dart';
import 'task_queue_screen.dart';
import 'tasks_repository.dart';

/// Деталі завдання: кроки в порядку пріоритету, поточний крок, сканування
/// QR і підтвердження кроку.
class TaskDetailScreen extends StatefulWidget {
  const TaskDetailScreen({
    super.key,
    required this.repository,
    required this.taskId,
  });

  final TasksApi repository;
  final int taskId;

  @override
  State<TaskDetailScreen> createState() => _TaskDetailScreenState();
}

class _TaskDetailScreenState extends State<TaskDetailScreen> {
  WarehouseTask? _task;
  String? _error;
  bool _busy = false;

  /// Результат останнього сканування для поточного кроку.
  ScanResult? _scan;
  String? _scanError;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _error = null;
    });
    try {
      final task = await widget.repository.task(widget.taskId);
      if (!mounted) return;
      setState(() {
        _task = task;
        _scan = null;
        _scanError = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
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
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _scanQr(WarehouseTaskStep step) async {
    final controller = TextEditingController();
    final qr = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('Сканування полиці'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Text(
              'Наведіть камеру на QR-код полиці або введіть його вручну.',
            ),
            const SizedBox(height: 12),
            TextField(
              controller: controller,
              autofocus: true,
              decoration: const InputDecoration(
                labelText: 'QR-код полиці',
                hintText: 'R1-1',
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

    final value = qr?.trim() ?? '';
    if (value.isEmpty || !mounted) return;

    setState(() {
      _busy = true;
      _scan = null;
      _scanError = null;
    });
    try {
      final result = await widget.repository.scan(widget.taskId, step.id, value);
      if (!mounted) return;
      setState(() => _scan = result);
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _scanError = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final task = _task;

    return Scaffold(
      appBar: AppBar(
        title: Text(task == null ? 'Завдання' : 'Накладна ${task.invoiceNumber}'),
        backgroundColor: AppColors.primary,
        foregroundColor: AppColors.onPrimary,
        actions: [
          IconButton(
            tooltip: 'Оновити',
            icon: const Icon(Icons.refresh),
            onPressed: _load,
          ),
        ],
      ),
      body: _buildBody(task),
    );
  }

  Widget _buildBody(WarehouseTask? task) {
    if (task == null) {
      if (_error != null) {
        return Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Text(
              _error!,
              textAlign: TextAlign.center,
              style: const TextStyle(color: AppColors.danger),
            ),
          ),
        );
      }
      return const Center(child: CircularProgressIndicator());
    }

    final current = task.currentStep;

    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Row(
          children: [
            TaskStatusChip(status: task.status),
            const Spacer(),
            Text(
              '${task.completedSteps} / ${task.steps.length} кроків',
              style: const TextStyle(color: AppColors.muted),
            ),
          ],
        ),
        const SizedBox(height: 8),
        ClipRRect(
          borderRadius: BorderRadius.circular(4),
          child: LinearProgressIndicator(
            value: task.progress,
            minHeight: 8,
            backgroundColor: AppColors.border,
          ),
        ),
        if (_error != null) ...[
          const SizedBox(height: 12),
          _Banner(text: _error!, tone: _BannerTone.error),
        ],
        const SizedBox(height: 16),
        if (task.status != TaskStatus.inProgress &&
            task.status != TaskStatus.completed &&
            task.status != TaskStatus.canceled)
          FilledButton.icon(
            onPressed: _busy
                ? null
                : () => _run(() => widget.repository.start(task.id)),
            icon: const Icon(Icons.play_arrow),
            label: const Text('Взяти в роботу'),
          ),
        const SizedBox(height: 16),
        const Text(
          'Кроки розміщення',
          style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
        ),
        const SizedBox(height: 8),
        for (final step in task.steps)
          _StepTile(
            step: step,
            isCurrent: current?.id == step.id,
          ),
        if (current != null && task.status != TaskStatus.completed) ...[
          const SizedBox(height: 20),
          _CurrentStepPanel(
            step: current,
            busy: _busy,
            scan: _scan,
            scanError: _scanError,
            onScan: () => _scanQr(current),
            onComplete: _scan == null
                ? null
                : () => _run(
                      () => widget.repository
                          .completeStep(task.id, current.id),
                    ),
          ),
        ],
        if (task.status == TaskStatus.completed) ...[
          const SizedBox(height: 20),
          const _Banner(
            text: 'Завдання виконано. Усі кроки розміщення підтверджені.',
            tone: _BannerTone.success,
          ),
        ],
      ],
    );
  }
}

class _StepTile extends StatelessWidget {
  const _StepTile({required this.step, required this.isCurrent});

  final WarehouseTaskStep step;
  final bool isCurrent;

  @override
  Widget build(BuildContext context) {
    final done = !step.isPending;
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: isCurrent ? AppColors.surface : Colors.transparent,
        border: Border.all(
          color: isCurrent ? AppColors.primary : AppColors.border,
        ),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(
            done ? Icons.check_circle : Icons.radio_button_unchecked,
            color: done ? AppColors.primary : AppColors.muted,
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${step.order + 1}. ${step.productName}',
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
                const SizedBox(height: 2),
                Text(
                  '${step.skuCode} · ${step.plannedQuantity} од.',
                  style: const TextStyle(color: AppColors.muted, fontSize: 13),
                ),
              ],
            ),
          ),
          if (isCurrent)
            const Text(
              'поточний',
              style: TextStyle(color: AppColors.primary, fontSize: 12),
            ),
        ],
      ),
    );
  }
}

class _CurrentStepPanel extends StatelessWidget {
  const _CurrentStepPanel({
    required this.step,
    required this.busy,
    required this.scan,
    required this.scanError,
    required this.onScan,
    required this.onComplete,
  });

  final WarehouseTaskStep step;
  final bool busy;
  final ScanResult? scan;
  final String? scanError;
  final VoidCallback onScan;
  final VoidCallback? onComplete;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: AppColors.surface,
        border: Border.all(color: AppColors.primary),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'Поточний крок',
            style: TextStyle(fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 4),
          Text('${step.productName} · ${step.plannedQuantity} од.'),
          const SizedBox(height: 12),
          if (scan == null && scanError == null) ...[
            const Text(
              'Скануйте QR полиці, на яку розміщуєте товар.',
              style: TextStyle(color: AppColors.muted),
            ),
            const SizedBox(height: 8),
          ],
          if (scan != null)
            _Banner(
              text: 'Полиця ${scan!.rackCode} · ${scan!.shelfCode} підтверджена',
              tone: _BannerTone.success,
            ),
          if (scanError != null) _Banner(text: scanError!, tone: _BannerTone.error),
          const SizedBox(height: 12),
          Row(
            children: [
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: busy ? null : onScan,
                  icon: const Icon(Icons.qr_code_scanner),
                  label: const Text('Сканувати QR'),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: FilledButton.icon(
                  onPressed: busy ? null : onComplete,
                  icon: const Icon(Icons.check),
                  label: const Text('Підтвердити крок'),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

enum _BannerTone { success, error }

class _Banner extends StatelessWidget {
  const _Banner({required this.text, required this.tone});

  final String text;
  final _BannerTone tone;

  @override
  Widget build(BuildContext context) {
    final isError = tone == _BannerTone.error;
    final color = isError ? AppColors.danger : AppColors.primary;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.08),
        border: Border.all(color: color.withValues(alpha: 0.4)),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        children: [
          Icon(
            isError ? Icons.error_outline : Icons.check_circle_outline,
            color: color,
            size: 18,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(text, style: TextStyle(color: color)),
          ),
        ],
      ),
    );
  }
}

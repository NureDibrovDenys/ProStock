import 'package:flutter/material.dart';

import '../../core/api_exception.dart';
import '../../core/theme.dart';
import 'task_detail_screen.dart';
import 'task_models.dart';
import 'tasks_repository.dart';

/// Черга завдань комірника: власні завдання та загальна черга складу.
class TaskQueueScreen extends StatefulWidget {
  const TaskQueueScreen({super.key, required this.repository});

  final TasksApi repository;

  @override
  State<TaskQueueScreen> createState() => _TaskQueueScreenState();
}

class _TaskQueueScreenState extends State<TaskQueueScreen> {
  late Future<List<WarehouseTask>> _future;

  @override
  void initState() {
    super.initState();
    _future = widget.repository.queue();
  }

  Future<void> _reload() async {
    setState(() {
      _future = widget.repository.queue();
    });
    await _future;
  }

  Future<void> _openTask(WarehouseTask task) async {
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => TaskDetailScreen(
          repository: widget.repository,
          taskId: task.id,
        ),
      ),
    );
    if (mounted) await _reload();
  }

  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: _reload,
      child: FutureBuilder<List<WarehouseTask>>(
        future: _future,
        builder: (context, snapshot) {
          if (snapshot.connectionState == ConnectionState.waiting) {
            return const Center(child: CircularProgressIndicator());
          }
          if (snapshot.hasError) {
            return ListView(
              children: [
                const SizedBox(height: 48),
                Padding(
                  padding: const EdgeInsets.all(16),
                  child: Text(
                    snapshot.error is ApiException
                        ? (snapshot.error as ApiException).message
                        : 'Не вдалося завантажити чергу завдань.',
                    textAlign: TextAlign.center,
                    style: const TextStyle(color: AppColors.danger),
                  ),
                ),
                Center(
                  child: OutlinedButton(
                    onPressed: _reload,
                    child: const Text('Спробувати ще раз'),
                  ),
                ),
              ],
            );
          }

          final tasks = snapshot.data ?? const <WarehouseTask>[];
          if (tasks.isEmpty) {
            return ListView(
              children: const [
                SizedBox(height: 64),
                Icon(Icons.inbox_outlined, size: 48, color: AppColors.muted),
                SizedBox(height: 12),
                Text(
                  'Черга порожня',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 18, fontWeight: FontWeight.w600),
                ),
                SizedBox(height: 6),
                Text(
                  'Нові завдання з\'являться після проведення прихідної накладної.',
                  textAlign: TextAlign.center,
                  style: TextStyle(color: AppColors.muted),
                ),
              ],
            );
          }

          return ListView.separated(
            padding: const EdgeInsets.all(16),
            itemCount: tasks.length,
            separatorBuilder: (_, __) => const SizedBox(height: 12),
            itemBuilder: (context, index) => TaskCard(
              task: tasks[index],
              onTap: () => _openTask(tasks[index]),
            ),
          );
        },
      ),
    );
  }
}

/// Картка завдання у черзі: накладна, статус і прогрес кроків.
class TaskCard extends StatelessWidget {
  const TaskCard({super.key, required this.task, this.onTap});

  final WarehouseTask task;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return Card(
      margin: EdgeInsets.zero,
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(12),
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(
                      'Накладна ${task.invoiceNumber}',
                      style: const TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                  TaskStatusChip(status: task.status),
                ],
              ),
              const SizedBox(height: 8),
              Text(
                'Кроків: ${task.completedSteps} з ${task.steps.length}',
                style: const TextStyle(color: AppColors.muted),
              ),
              const SizedBox(height: 8),
              ClipRRect(
                borderRadius: BorderRadius.circular(4),
                child: LinearProgressIndicator(
                  value: task.progress,
                  minHeight: 6,
                  backgroundColor: AppColors.border,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class TaskStatusChip extends StatelessWidget {
  const TaskStatusChip({super.key, required this.status});

  final TaskStatus status;

  @override
  Widget build(BuildContext context) {
    final color = switch (status) {
      TaskStatus.completed => AppColors.primary,
      TaskStatus.inProgress => const Color(0xFF1D4ED8),
      TaskStatus.assigned => AppColors.primarySoft,
      TaskStatus.canceled => AppColors.danger,
      TaskStatus.queued => AppColors.muted,
    };

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        status.label,
        style: TextStyle(
          color: color,
          fontSize: 12,
          fontWeight: FontWeight.w600,
        ),
      ),
    );
  }
}

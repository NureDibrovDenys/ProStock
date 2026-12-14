import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import '../../core/api_exception.dart';
import '../../core/theme.dart';
import '../auth/auth_user.dart';
import '../shelves/shelf_contents.dart';
import 'task_detail_screen.dart';
import 'task_models.dart';
import 'tasks_repository.dart';

/// Черга завдань комірника: власні завдання та загальна черга складу.
class TaskQueueScreen extends StatefulWidget {
  const TaskQueueScreen({
    super.key,
    required this.repository,
    this.user,
    this.onScanShelf,
    this.shelves,
  });

  final TasksApi repository;
  final AuthUser? user;

  /// Для перегляду вмісту полиці з екрана завдання.
  final ShelvesApi? shelves;

  /// Сканувати QR полиці й подивитися її вміст.
  final VoidCallback? onScanShelf;

  @override
  State<TaskQueueScreen> createState() => _TaskQueueScreenState();
}

enum _QueueFilter { all, created, inProgress, completed }

extension _QueueFilterLabel on _QueueFilter {
  String get label => switch (this) {
        _QueueFilter.all => 'Усі',
        _QueueFilter.created => 'Створено',
        _QueueFilter.inProgress => 'В процесі',
        _QueueFilter.completed => 'Виконано',
      };

  /// Фільтр іде на сервер. «Усі» - активні й виконані (скасовані не показуємо);
  /// сервер ставить виконані після активних, найсвіжіші першими.
  List<TaskStatus>? get statuses => switch (this) {
        _QueueFilter.all => const [
            TaskStatus.queued,
            TaskStatus.assigned,
            TaskStatus.inProgress,
            TaskStatus.completed,
          ],
        _QueueFilter.created => const [TaskStatus.queued, TaskStatus.assigned],
        _QueueFilter.inProgress => const [TaskStatus.inProgress],
        _QueueFilter.completed => const [TaskStatus.completed],
      };
}

class _TaskQueueScreenState extends State<TaskQueueScreen> {
  _QueueFilter _filter = _QueueFilter.all;
  List<WarehouseTask> _tasks = const [];
  int _total = 0;
  bool _loading = true;
  bool _loadingMore = false;
  Object? _error;

  /// Номер запиту: відповідь на застарілий фільтр не перезаписує новий.
  int _generation = 0;

  bool get _hasMore => _tasks.length < _total;

  @override
  void initState() {
    super.initState();
    _reload();
  }

  Future<void> _reload() async {
    final generation = ++_generation;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final page = await widget.repository.queue(statuses: _filter.statuses);
      if (!mounted || generation != _generation) return;
      setState(() {
        _tasks = page.items;
        _total = page.total;
        _loading = false;
      });
    } catch (error) {
      if (!mounted || generation != _generation) return;
      setState(() {
        _error = error;
        _loading = false;
      });
    }
  }

  Future<void> _loadMore() async {
    if (_loadingMore || !_hasMore) return;
    final generation = _generation;
    setState(() => _loadingMore = true);
    try {
      final page = await widget.repository.queue(
        statuses: _filter.statuses,
        offset: _tasks.length,
      );
      if (!mounted || generation != _generation) return;
      final known = {for (final task in _tasks) task.id};
      setState(() {
        _tasks = [..._tasks, ...page.items.where((task) => !known.contains(task.id))];
        _total = page.total;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.maybeOf(context)?.showSnackBar(SnackBar(content: Text(e.message)));
    } finally {
      if (mounted) setState(() => _loadingMore = false);
    }
  }

  void _selectFilter(_QueueFilter filter) {
    if (filter == _filter) return;
    setState(() => _filter = filter);
    _reload();
  }

  Future<void> _openTask(WarehouseTask task) async {
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => TaskDetailScreen(
          repository: widget.repository,
          taskId: task.id,
          shelves: widget.shelves,
        ),
      ),
    );
    if (mounted) await _reload();
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        _QueueHeader(user: widget.user, onScanShelf: widget.onScanShelf),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
          child: ScrollConfiguration(
            behavior: ScrollConfiguration.of(context).copyWith(
              dragDevices: {
                PointerDeviceKind.touch,
                PointerDeviceKind.mouse,
                PointerDeviceKind.trackpad,
              },
            ),
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: [
                  for (final filter in _QueueFilter.values) ...[
                    _FilterChip(
                      label: filter.label,
                      active: _filter == filter,
                      onTap: () => _selectFilter(filter),
                    ),
                    const SizedBox(width: 8),
                  ],
                ],
              ),
            ),
          ),
        ),
        Expanded(child: _buildList()),
      ],
    );
  }

  Widget _buildList() {
    return RefreshIndicator(
      onRefresh: _reload,
      child: Builder(
        builder: (context) {
          if (_loading) {
            return const Center(child: CircularProgressIndicator());
          }
          final error = _error;
          if (error != null) {
            return ListView(
              children: [
                const SizedBox(height: 48),
                Padding(
                  padding: const EdgeInsets.all(16),
                  child: Text(
                    error is ApiException
                        ? error.message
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

          final tasks = _tasks;
          if (tasks.isEmpty) {
            final isQueue = _filter == _QueueFilter.all;
            return ListView(
              children: [
                const SizedBox(height: 64),
                const Icon(Icons.inbox_outlined, size: 48, color: AppColors.muted),
                const SizedBox(height: 12),
                Text(
                  isQueue ? 'Черга порожня' : 'Немає завдань у цьому фільтрі',
                  textAlign: TextAlign.center,
                  style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w600),
                ),
                const SizedBox(height: 6),
                if (isQueue)
                  const Text(
                    'Нові завдання з\'являться, коли менеджер створить їх з проведеної накладної.',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: AppColors.muted),
                  ),
              ],
            );
          }

          return NotificationListener<ScrollNotification>(
            // Підвантажуємо наступну сторінку, коли до кінця списку лишається небагато
            onNotification: (notification) {
              if (notification.metrics.extentAfter < 300) _loadMore();
              return false;
            },
            child: ListView.separated(
              padding: const EdgeInsets.all(16),
              itemCount: tasks.length + (_hasMore ? 1 : 0),
              separatorBuilder: (_, _) => const SizedBox(height: 12),
              itemBuilder: (context, index) {
                if (index == tasks.length) {
                  return Center(
                    child: _loadingMore
                        ? const Padding(
                            padding: EdgeInsets.all(8),
                            child: CircularProgressIndicator(),
                          )
                        : TextButton(
                            onPressed: _loadMore,
                            child: Text('Показати ще (${_total - tasks.length})'),
                          ),
                  );
                }
                return TaskCard(
                  task: tasks[index],
                  onTap: () => _openTask(tasks[index]),
                );
              },
            ),
          );
        },
      ),
    );
  }
}

/// Оливкова шапка з назвою, користувачем і індикатором зв'язку.
class _QueueHeader extends StatelessWidget {
  const _QueueHeader({this.user, this.onScanShelf});

  final AuthUser? user;
  final VoidCallback? onScanShelf;

  @override
  Widget build(BuildContext context) {
    final subtitle = user == null
        ? 'Черга завдань складу'
        : '${user!.fullName}${user!.warehouseId != null ? ' · Склад №${user!.warehouseId}' : ''}';
    return Container(
      width: double.infinity,
      color: AppColors.primary,
      child: SafeArea(
        bottom: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 20),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'Мої завдання',
                      style: TextStyle(
                        color: AppColors.onPrimary,
                        fontSize: 24,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      subtitle,
                      style: TextStyle(
                        color: AppColors.onPrimary.withValues(alpha: 0.75),
                        fontSize: 13,
                      ),
                    ),
                  ],
                ),
              ),
              if (onScanShelf != null) ...[
                Material(
                  color: AppColors.onPrimary.withValues(alpha: 0.2),
                  borderRadius: BorderRadius.circular(999),
                  child: InkWell(
                    onTap: onScanShelf,
                    borderRadius: BorderRadius.circular(999),
                    child: const Padding(
                      padding: EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(Icons.shelves, size: 14, color: AppColors.onPrimary),
                          SizedBox(width: 6),
                          Text(
                            'Полиця',
                            style: TextStyle(color: AppColors.onPrimary, fontSize: 12),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
              ],
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                decoration: BoxDecoration(
                  color: AppColors.onPrimary.withValues(alpha: 0.2),
                  borderRadius: BorderRadius.circular(999),
                ),
                child: const Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.wifi, size: 14, color: AppColors.onPrimary),
                    SizedBox(width: 6),
                    Text(
                      'Онлайн',
                      style: TextStyle(color: AppColors.onPrimary, fontSize: 12),
                    ),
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

class _FilterChip extends StatelessWidget {
  const _FilterChip({
    required this.label,
    required this.active,
    required this.onTap,
  });

  final String label;
  final bool active;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: active ? AppColors.primary : AppColors.surface,
      borderRadius: BorderRadius.circular(999),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(999),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(999),
            border: Border.all(
              color: active ? AppColors.primary : AppColors.border,
            ),
          ),
          child: Text(
            label,
            style: TextStyle(
              color: active ? AppColors.onPrimary : AppColors.text,
              fontSize: 13,
              fontWeight: FontWeight.w600,
            ),
          ),
        ),
      ),
    );
  }
}

/// Картка завдання у черзі: тип, статус, пріоритет і прогрес кроків.
class TaskCard extends StatelessWidget {
  const TaskCard({super.key, required this.task, this.onTap});

  final WarehouseTask task;
  final VoidCallback? onTap;

  IconData get _typeIcon => switch (task.type) {
        TaskType.putaway => Icons.inventory_2_outlined,
        TaskType.picking => Icons.shopping_cart_outlined,
      };

  @override
  Widget build(BuildContext context) {
    final active = task.status == TaskStatus.inProgress;
    return Material(
      color: AppColors.surface,
      borderRadius: BorderRadius.circular(16),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(16),
        child: Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(16),
            border: Border.all(
              color: active ? AppColors.warning : AppColors.border,
              width: active ? 1.5 : 1,
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Container(
                    width: 40,
                    height: 40,
                    decoration: BoxDecoration(
                      color: AppColors.iconSoft,
                      borderRadius: BorderRadius.circular(10),
                    ),
                    child: Icon(_typeIcon, color: AppColors.primary, size: 22),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Text(
                      task.type.label,
                      style: const TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                  TaskStatusChip(status: task.status),
                ],
              ),
              const SizedBox(height: 12),
              Text(
                'Завдання #${task.id} · Накладна ${task.invoiceNumber}',
                style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
              ),
              const SizedBox(height: 10),
              Row(
                children: [
                  _PriorityDots(count: task.priorityDots),
                  const SizedBox(width: 8),
                  Flexible(
                    child: Text(
                      'Пріоритет ${task.priority}',
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(color: AppColors.muted, fontSize: 12),
                    ),
                  ),
                  const SizedBox(width: 8),
                  if (task.createdLabel.isNotEmpty) ...[
                    const Icon(Icons.schedule, size: 14, color: AppColors.muted),
                    const SizedBox(width: 4),
                    Flexible(
                      child: Text(
                        task.createdLabel,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(color: AppColors.muted, fontSize: 12),
                      ),
                    ),
                  ],
                ],
              ),
              const SizedBox(height: 12),
              Text(
                '${task.completedSteps} з ${task.totalSteps} кроків',
                style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
              ),
              const SizedBox(height: 6),
              ClipRRect(
                borderRadius: BorderRadius.circular(4),
                child: LinearProgressIndicator(
                  value: task.progress,
                  minHeight: 6,
                  color: AppColors.primary,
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

class _PriorityDots extends StatelessWidget {
  const _PriorityDots({required this.count});

  final int count;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        for (var i = 0; i < 5; i++) ...[
          Container(
            width: 8,
            height: 8,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: i < count ? AppColors.priority : AppColors.border,
            ),
          ),
          if (i < 4) const SizedBox(width: 3),
        ],
      ],
    );
  }
}

class TaskStatusChip extends StatelessWidget {
  const TaskStatusChip({super.key, required this.status});

  final TaskStatus status;

  @override
  Widget build(BuildContext context) {
    final (color, background, icon) = switch (status) {
      TaskStatus.completed => (
          AppColors.success,
          AppColors.successSoft,
          Icons.check,
        ),
      TaskStatus.inProgress => (
          AppColors.warningChipText,
          AppColors.warningChip,
          Icons.refresh,
        ),
      TaskStatus.assigned => (
          AppColors.primary,
          AppColors.iconSoft,
          Icons.person_outline,
        ),
      TaskStatus.canceled => (
          AppColors.danger,
          AppColors.danger.withValues(alpha: 0.1),
          Icons.cancel_outlined,
        ),
      TaskStatus.queued => (
          AppColors.muted,
          AppColors.neutralChip,
          Icons.schedule,
        ),
    };

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 13, color: color),
          const SizedBox(width: 5),
          Text(
            status.label,
            style: TextStyle(
              color: color,
              fontSize: 12,
              fontWeight: FontWeight.w600,
            ),
          ),
        ],
      ),
    );
  }
}

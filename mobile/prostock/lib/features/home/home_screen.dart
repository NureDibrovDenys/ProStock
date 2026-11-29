import 'package:flutter/material.dart';

import '../../core/theme.dart';
import '../auth/auth_controller.dart';
import '../tasks/task_queue_screen.dart';
import '../tasks/tasks_repository.dart';

/// Головний екран комірника: черга завдань складу.
class HomeScreen extends StatelessWidget {
  const HomeScreen({super.key, required this.auth});

  final AuthController auth;

  @override
  Widget build(BuildContext context) {
    final user = auth.user!;
    final repository = TasksRepository(auth.api);

    return Scaffold(
      appBar: AppBar(
        title: const Text('Завдання комірника'),
        backgroundColor: AppColors.primary,
        foregroundColor: AppColors.onPrimary,
        actions: [
          IconButton(
            tooltip: 'Вийти',
            icon: const Icon(Icons.logout),
            onPressed: auth.logout,
          ),
        ],
      ),
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 8),
            child: Text(
              '${user.fullName}${user.warehouseId != null ? ' · склад №${user.warehouseId}' : ''}',
              style: const TextStyle(color: AppColors.muted),
            ),
          ),
          Expanded(child: TaskQueueScreen(repository: repository)),
        ],
      ),
    );
  }
}

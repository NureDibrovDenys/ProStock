import 'package:flutter/material.dart';

import '../../core/theme.dart';
import '../auth/auth_controller.dart';
import '../profile/profile_screen.dart';
import '../shelves/shelf_contents.dart';
import '../shelves/shelf_contents_screen.dart';
import '../tasks/scanner_screen.dart';
import '../tasks/task_queue_screen.dart';
import '../tasks/tasks_repository.dart';

/// Головний екран комірника: черга завдань, сканер і профіль
/// з нижньою навігацією, як у макеті.
class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, required this.auth});

  final AuthController auth;

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  late final TasksRepository _repository;
  late final ShelvesRepository _shelves;
  int _index = 0;
  int _queueVersion = 0;

  @override
  void initState() {
    super.initState();
    _repository = TasksRepository(widget.auth.api);
    _shelves = ShelvesRepository(widget.auth.api);
  }

  void _exitScanner() {
    setState(() {
      _index = 0;
      _queueVersion++;
    });
  }

  /// Перегляд вмісту полиці за її QR - з черги або зі сканера без активного завдання.
  void _scanShelf() => scanShelf(context, _shelves, widget.auth.user?.warehouseId);

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: IndexedStack(
        index: _index,
        children: [
          TaskQueueScreen(
            key: ValueKey(_queueVersion),
            repository: _repository,
            user: widget.auth.user,
            onScanShelf: _scanShelf,
            shelves: _shelves,
          ),
          ScannerScreen(
            repository: _repository,
            onExit: _exitScanner,
            isActive: _index == 1,
            onScanShelf: _scanShelf,
          ),
          ProfileScreen(auth: widget.auth),
        ],
      ),
      bottomNavigationBar: _index == 1
          ? null
          : _BottomBar(
              index: _index,
              onTap: (index) => setState(() => _index = index),
            ),
    );
  }
}

class _BottomBar extends StatelessWidget {
  const _BottomBar({required this.index, required this.onTap});

  final int index;
  final ValueChanged<int> onTap;

  static const _items = [
    (Icons.assignment_outlined, 'Завдання'),
    (Icons.qr_code_scanner, 'Сканер'),
    (Icons.person_outline, 'Профіль'),
  ];

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: const BoxDecoration(
        color: AppColors.surface,
        border: Border(top: BorderSide(color: AppColors.border)),
      ),
      child: SafeArea(
        top: false,
        child: Row(
          children: [
            for (var i = 0; i < _items.length; i++)
              Expanded(
                child: InkWell(
                  onTap: () => onTap(i),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(vertical: 10),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(
                          _items[i].$1,
                          size: 24,
                          color: i == index ? AppColors.primary : AppColors.muted,
                        ),
                        const SizedBox(height: 4),
                        Text(
                          _items[i].$2,
                          style: TextStyle(
                            fontSize: 11,
                            fontWeight:
                                i == index ? FontWeight.w600 : FontWeight.w400,
                            color: i == index ? AppColors.primary : AppColors.muted,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:prostock/core/api_exception.dart';
import 'package:prostock/features/tasks/scanner_screen.dart';
import 'package:prostock/features/tasks/task_detail_screen.dart';
import 'package:prostock/features/tasks/task_models.dart';
import 'package:prostock/features/tasks/task_queue_screen.dart';
import 'package:prostock/features/tasks/tasks_repository.dart';

WarehouseTask buildTask({
  TaskStatus status = TaskStatus.inProgress,
  TaskStepStatus firstStep = TaskStepStatus.pending,
}) {
  return WarehouseTask.fromJson({
    'task_id': 7,
    'inbound_order_id': 1,
    'invoice_number': 'INV-1',
    'task_status': switch (status) {
      TaskStatus.queued => 'new',
      TaskStatus.assigned => 'assigned',
      TaskStatus.inProgress => 'in_progress',
      TaskStatus.completed => 'completed',
      TaskStatus.canceled => 'canceled',
    },
    'priority': 1,
    'steps': [
      {
        'step_id': 1,
        'product_name': 'Коробка',
        'sku_code': 'SKU-1',
        'planned_quantity': '5.00',
        'actual_quantity': '0.00',
        'target_shelf_id': 3,
        'target_shelf_code': 'R1-1',
        'target_shelf_qr': 'QR-R1-1',
        'step_status': firstStep == TaskStepStatus.completed ? 'completed' : 'pending',
        'step_order': 0,
      },
      {
        'step_id': 2,
        'product_name': 'Пакет',
        'sku_code': 'SKU-2',
        'planned_quantity': '2.00',
        'actual_quantity': '0.00',
        'target_shelf_id': 4,
        'step_status': 'pending',
        'step_order': 1,
      },
    ],
  });
}

class FakeTasksApi implements TasksApi {
  FakeTasksApi({WarehouseTask? task}) : _task = task ?? buildTask();

  WarehouseTask _task;
  bool failScan = false;
  int scanCalls = 0;

  @override
  Future<List<WarehouseTask>> queue() async => [_task];

  @override
  Future<WarehouseTask> task(int taskId) async => _task;

  @override
  Future<WarehouseTask> start(int taskId) async => _task;

  @override
  Future<ScanResult> scan(int taskId, int stepId, String qr) async {
    scanCalls++;
    if (failScan) {
      throw const ApiException(
        'QR-код не відповідає цільовій полиці: очікували R1-1, відскановано R2-1',
        statusCode: 409,
      );
    }
    return const ScanResult(
      shelfId: 3,
      shelfCode: 'R1-1',
      rackCode: 'R1',
      nextStepId: 2,
    );
  }

  @override
  Future<WarehouseTask> completeStep(int taskId, int stepId) async {
    _task = buildTask(status: TaskStatus.completed, firstStep: TaskStepStatus.completed);
    return _task;
  }

  @override
  Future<List<LpnContainer>> lpnContainers(int orderId) async => const [
        LpnContainer(
          id: 1,
          qr: 'LPN-1',
          quantity: '5',
          shelfId: 3,
          shelfCode: 'R1-1',
          rackCode: 'R1',
        ),
      ];
}

void main() {
  testWidgets('картка черги показує накладну, статус і прогрес', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: TaskCard(task: buildTask()),
        ),
      ),
    );

    expect(find.text('Завдання #7 · Накладна INV-1'), findsOneWidget);
    expect(find.text('В процесі'), findsOneWidget);
    expect(find.text('0 з 2 кроків'), findsOneWidget);
  });

  testWidgets('екран деталей показує кроки в порядку пріоритету', (tester) async {
    final api = FakeTasksApi();

    await tester.pumpWidget(
      MaterialApp(
        home: TaskDetailScreen(repository: api, taskId: 7),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('1. Коробка'), findsOneWidget);
    expect(find.text('2. Пакет'), findsOneWidget);
    expect(find.text('0 / 2 кроків'), findsOneWidget);
    expect(find.text('Поточний крок'), findsOneWidget);
    expect(find.text('поточний'), findsOneWidget);
  });

  testWidgets('успішне сканування показує полицю і дозволяє підтвердити крок',
      (tester) async {
    final api = FakeTasksApi();

    await tester.pumpWidget(
      MaterialApp(
        home: TaskDetailScreen(repository: api, taskId: 7),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('Сканувати QR'));
    await tester.pumpAndSettle();

    await tester.enterText(find.byType(TextField), 'R1-1');
    await tester.tap(find.text('Перевірити'));
    await tester.pumpAndSettle();

    expect(find.text('Полиця R1 · R1-1 підтверджена'), findsOneWidget);
    expect(api.scanCalls, 1);

    await tester.tap(find.text('Підтвердити крок'));
    await tester.pumpAndSettle();

    expect(find.text('Завдання виконано. Усі кроки розміщення підтверджені.'),
        findsOneWidget);
  });

  testWidgets('розбіжність QR показує помилку і не дає підтвердити крок',
      (tester) async {
    final api = FakeTasksApi()..failScan = true;

    await tester.pumpWidget(
      MaterialApp(
        home: TaskDetailScreen(repository: api, taskId: 7),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('Сканувати QR'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'R2-1');
    await tester.tap(find.text('Перевірити'));
    await tester.pumpAndSettle();

    expect(
      find.textContaining('QR-код не відповідає цільовій полиці'),
      findsOneWidget,
    );

    final button = tester.widget<FilledButton>(
      find.widgetWithText(FilledButton, 'Підтвердити крок'),
    );
    expect(button.onPressed, isNull);
  });

  testWidgets('порожня черга показує підказку', (tester) async {
    final api = _EmptyTasksApi();

    await tester.pumpWidget(
      MaterialApp(home: Scaffold(body: TaskQueueScreen(repository: api))),
    );
    await tester.pumpAndSettle();

    expect(find.text('Черга порожня'), findsOneWidget);
  });

  testWidgets('сканер: правильний QR підтверджує полицю і пропонує LPN',
      (tester) async {
    final api = FakeTasksApi();

    await tester.pumpWidget(
      MaterialApp(home: ScannerScreen(repository: api)),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    expect(find.text('Скануємо: полиця R1-1'), findsOneWidget);
    expect(find.text('Що очікуємо'), findsOneWidget);

    await tester.tap(find.text('Демо: правильний QR'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    expect(find.text('Полицю підтверджено'), findsOneWidget);
    expect(find.text('Сканувати LPN'), findsOneWidget);
    expect(api.scanCalls, 1);
  });

  testWidgets('сканер: інший QR показує помилку з очікуваним кодом',
      (tester) async {
    final api = FakeTasksApi()..failScan = true;

    await tester.pumpWidget(
      MaterialApp(home: ScannerScreen(repository: api)),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    await tester.tap(find.text('Демо: інший QR'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    expect(find.text('Полицю не підтверджено'), findsOneWidget);
    expect(find.text('Очікували'), findsOneWidget);
    expect(find.text('Відскановано'), findsOneWidget);
    expect(find.text('Сканувати ще раз'), findsOneWidget);
  });

  testWidgets('сканер: фаза LPN підтверджує контейнер і завершує крок',
      (tester) async {
    final api = FakeTasksApi();

    await tester.pumpWidget(
      MaterialApp(home: ScannerScreen(repository: api)),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    await tester.tap(find.text('Демо: правильний QR'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    await tester.tap(find.text('Сканувати LPN'));
    await tester.pump();

    expect(find.text('Скануємо: контейнер LPN-1'), findsOneWidget);

    await tester.tap(find.text('Демо: правильний QR'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    expect(find.text('Контейнер підтверджено'), findsOneWidget);
    expect(find.text('На головну'), findsOneWidget);
  });
}

class _EmptyTasksApi extends FakeTasksApi {
  @override
  Future<List<WarehouseTask>> queue() async => const [];
}

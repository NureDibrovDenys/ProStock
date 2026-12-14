import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:prostock/core/api_exception.dart';
import 'package:prostock/features/shelves/shelf_contents.dart';
import 'package:prostock/features/tasks/scanner_screen.dart';
import 'package:prostock/features/tasks/task_detail_screen.dart';
import 'package:prostock/features/tasks/task_models.dart';
import 'package:prostock/features/tasks/task_queue_screen.dart';
import 'package:prostock/features/tasks/tasks_repository.dart';

const _accepted = '2026-12-03T10:00:00Z';

Map<String, dynamic> _stepJson({
  required int id,
  required String product,
  required String lpn,
  required String shelf,
  required int order,
  String status = 'pending',
  bool lpnAccepted = false,
  bool shelfConfirmed = false,
}) {
  return {
    'step_id': id,
    'product_name': product,
    'sku_code': 'SKU-$id',
    'planned_quantity': '5.00',
    'actual_quantity': status == 'completed' ? '5.00' : '0.00',
    'target_shelf_id': id + 2,
    'target_shelf_code': shelf,
    'target_shelf_qr': 'QR-$shelf',
    'target_rack_code': 'R1',
    'step_status': status,
    'step_order': order,
    'lpn_container_id': id,
    'lpn_qr': lpn,
    'lpn_status': status == 'completed'
        ? 'stored'
        : lpnAccepted
            ? 'received'
            : 'planned',
    'lpn_accepted_at': lpnAccepted || status == 'completed' ? _accepted : null,
    'shelf_confirmed_at': shelfConfirmed || status == 'completed' ? _accepted : null,
  };
}

/// Завдання з двома кроками: LPN-1 → R1-1, LPN-2 → R1-2.
Map<String, dynamic> _taskJson({
  String status = 'in_progress',
  List<Map<String, dynamic>>? steps,
}) {
  return {
    'task_id': 7,
    'inbound_order_id': 1,
    'warehouse_id': 1,
    'invoice_number': 'INV-1',
    'task_status': status,
    'priority': 1,
    'steps': steps ??
        [
          _stepJson(id: 1, product: 'Коробка', lpn: 'LPN-1', shelf: 'R1-1', order: 0),
          _stepJson(id: 2, product: 'Пакет', lpn: 'LPN-2', shelf: 'R1-2', order: 1),
        ],
  };
}

WarehouseTask buildTask() => WarehouseTask.fromJson(_taskJson());

/// Фейк API, що тримає стан кроків як сервер: LPN → полиця → підтвердження.
class FakeTasksApi implements TasksApi {
  FakeTasksApi({Map<String, dynamic>? task}) : _json = task ?? _taskJson();

  final Map<String, dynamic> _json;
  final List<List<TaskStatus>?> queueRequests = [];
  int acceptCalls = 0;
  int scanCalls = 0;

  List<Map<String, dynamic>> get _steps =>
      (_json['steps'] as List).cast<Map<String, dynamic>>();

  Map<String, dynamic> _step(int stepId) =>
      _steps.firstWhere((step) => step['step_id'] == stepId);

  WarehouseTask get _task => WarehouseTask.fromJson(_json);

  @override
  Future<TaskPage> queue({
    List<TaskStatus>? statuses,
    int offset = 0,
    int limit = kTaskPageSize,
  }) async {
    queueRequests.add(statuses);
    // Як `GET /tasks`: лише лічильники, без кроків
    final queueItem = {
      ..._json,
      'steps': <dynamic>[],
      'total_steps': _steps.length,
      'completed_steps': _steps.where((s) => s['step_status'] == 'completed').length,
    };
    return TaskPage(items: [WarehouseTask.fromJson(queueItem)], total: 1);
  }

  @override
  Future<WarehouseTask> task(int taskId) async => _task;

  @override
  Future<WarehouseTask> start(int taskId) async {
    _json['task_status'] = 'in_progress';
    return _task;
  }

  @override
  Future<LpnScanResult> acceptLpn(int taskId, int stepId, String qr) async {
    acceptCalls++;
    final step = _step(stepId);
    if (qr != step['lpn_qr']) {
      throw ApiException(
        'LPN не відповідає кроку: очікували ${step['lpn_qr']}, відскановано $qr',
        statusCode: 409,
      );
    }
    step['lpn_accepted_at'] = _accepted;
    step['lpn_status'] = 'received';
    return LpnScanResult.fromJson({
      'step_id': stepId,
      'lpn_qr': qr,
      'lpn_status': 'received',
      'lpn_accepted_at': _accepted,
      'product_name': step['product_name'],
      'planned_quantity': step['planned_quantity'],
      'target_shelf_code': step['target_shelf_code'],
      'target_rack_code': step['target_rack_code'],
    });
  }

  @override
  Future<ScanResult> scan(int taskId, int stepId, String qr) async {
    scanCalls++;
    final step = _step(stepId);
    if (step['lpn_accepted_at'] == null) {
      throw const ApiException('Спершу відскануйте LPN', statusCode: 409);
    }
    if (qr != step['target_shelf_qr'] && qr != step['target_shelf_code']) {
      throw ApiException(
        'QR-код не відповідає цільовій полиці: очікували ${step['target_shelf_code']}, відскановано $qr',
        statusCode: 409,
      );
    }
    step['shelf_confirmed_at'] = _accepted;
    return ScanResult(
      shelfId: step['target_shelf_id'] as int,
      shelfCode: step['target_shelf_code'] as String,
      rackCode: 'R1',
      nextStepId: null,
    );
  }

  @override
  Future<WarehouseTask> completeStep(int taskId, int stepId, {String? actualQuantity}) async {
    final step = _step(stepId);
    if (step['lpn_accepted_at'] == null || step['shelf_confirmed_at'] == null) {
      throw const ApiException('Спершу відскануйте LPN', statusCode: 409);
    }
    step['step_status'] = 'completed';
    step['lpn_status'] = 'stored';
    if (_steps.every((s) => s['step_status'] == 'completed')) {
      _json['task_status'] = 'completed';
    }
    return _task;
  }

  @override
  Future<List<ShelfInfo>> rackShelves(int warehouseId, String rackCode) async =>
      const [];
}

/// Стелаж R1 з двома полицями - щоб на екрані кроку був список полиць.
class _FakeTasksWithShelves extends FakeTasksApi {
  @override
  Future<List<ShelfInfo>> rackShelves(int warehouseId, String rackCode) async => const [
        ShelfInfo(id: 11, code: 'R1-1', isOccupied: true, fillPercent: 40),
        ShelfInfo(id: 12, code: 'R1-2', isOccupied: false, fillPercent: 0),
      ];
}

class _FakeShelves implements ShelvesApi {
  final requested = <String>[];

  @override
  Future<ShelfContents> contentsByQr(int warehouseId, String qr) => throw UnimplementedError();

  @override
  Future<ShelfContents> contentsById(int warehouseId, String rackCode, int shelfId) async {
    requested.add('$warehouseId/$rackCode/$shelfId');
    return ShelfContents.fromJson({
      'shelf_id': shelfId,
      'shelf_code': 'R1-2',
      'rack_code': rackCode,
      'items': const [],
      'lpn_containers': const [],
    });
  }
}

Future<void> _settle(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 100));
}

Future<void> _enterCode(WidgetTester tester, String code) async {
  await tester.enterText(find.byType(TextField), code);
  await tester.tap(find.text('Перевірити'));
  await tester.pumpAndSettle();
}

void main() {
  // ── Моделі ────────────────────────────────────────────────────────────────

  test('фаза кроку береться з сервера: LPN → полиця → підтвердження', () {
    WarehouseTaskStep step({bool lpn = false, bool shelf = false, String status = 'pending'}) =>
        WarehouseTaskStep.fromJson(_stepJson(
          id: 1,
          product: 'Коробка',
          lpn: 'LPN-1',
          shelf: 'R1-1',
          order: 0,
          status: status,
          lpnAccepted: lpn,
          shelfConfirmed: shelf,
        ));

    expect(step().phase, StepPhase.lpn);
    expect(step(lpn: true).phase, StepPhase.shelf);
    expect(step(lpn: true, shelf: true).phase, StepPhase.confirm);
    expect(step(status: 'completed').phase, StepPhase.done);
    expect(step().lpnQr, 'LPN-1');
    expect(step().lpnStatus, LpnStatus.planned);
  });

  // ── Черга ─────────────────────────────────────────────────────────────────

  testWidgets('картка черги показує накладну, статус і прогрес', (tester) async {
    await tester.pumpWidget(
      MaterialApp(home: Scaffold(body: TaskCard(task: buildTask()))),
    );

    expect(find.text('Завдання #7 · Накладна INV-1'), findsOneWidget);
    expect(find.text('В процесі'), findsOneWidget);
    expect(find.text('0 з 2 кроків'), findsOneWidget);
  });

  testWidgets('картка черги рахує кроки з лічильників, коли кроків немає',
      (tester) async {
    final queueItem = WarehouseTask.fromJson({
      ..._taskJson(),
      'steps': <dynamic>[],
      'total_steps': 3,
      'completed_steps': 1,
    });

    await tester.pumpWidget(
      MaterialApp(home: Scaffold(body: TaskCard(task: queueItem))),
    );

    expect(find.text('1 з 3 кроків'), findsOneWidget);
  });

  testWidgets('порожня черга показує підказку', (tester) async {
    await tester.pumpWidget(
      MaterialApp(home: Scaffold(body: TaskQueueScreen(repository: _EmptyTasksApi()))),
    );
    await tester.pumpAndSettle();

    expect(find.text('Черга порожня'), findsOneWidget);
  });

  testWidgets('фільтр «Виконано» запитує в сервера завершені завдання',
      (tester) async {
    final api = FakeTasksApi();
    await tester.pumpWidget(
      MaterialApp(home: Scaffold(body: TaskQueueScreen(repository: api))),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('Виконано'));
    await tester.pumpAndSettle();

    // «Усі» - активні й виконані (без скасованих)
    expect(api.queueRequests.first, [
      TaskStatus.queued,
      TaskStatus.assigned,
      TaskStatus.inProgress,
      TaskStatus.completed,
    ]);
    expect(api.queueRequests.last, [TaskStatus.completed]);
  });

  // ── Деталі завдання ───────────────────────────────────────────────────────

  testWidgets('екран деталей показує поточний крок з LPN і полицею', (tester) async {
    await tester.pumpWidget(
      MaterialApp(home: TaskDetailScreen(repository: FakeTasksApi(), taskId: 7)),
    );
    await tester.pumpAndSettle();

    expect(find.text('Крок 1 з 2'), findsOneWidget);
    expect(find.text('Перенесіть контейнер LPN-1 на полицю R1-1'), findsOneWidget);
    expect(find.text('Сканувати LPN'), findsOneWidget);
    expect(find.text('Сканувати полицю'), findsNothing);
  });

  testWidgets('деталі: тап по полиці стелажа відкриває її вміст', (tester) async {
    tester.view.physicalSize = const Size(800, 2000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final shelves = _FakeShelves();
    await tester.pumpWidget(
      MaterialApp(
        home: TaskDetailScreen(repository: _FakeTasksWithShelves(), taskId: 7, shelves: shelves),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('R1-2'));
    await tester.pumpAndSettle();

    expect(shelves.requested, ['1/R1/12']);
    expect(find.text('Полиця R1-2'), findsWidgets);
    expect(find.text('На цій полиці зараз порожньо.'), findsOneWidget);
  });

  testWidgets('деталі: без ShelvesApi полиці не клікаються', (tester) async {
    await tester.pumpWidget(
      MaterialApp(home: TaskDetailScreen(repository: _FakeTasksWithShelves(), taskId: 7)),
    );
    await tester.pumpAndSettle();

    expect(find.byIcon(Icons.chevron_right), findsNothing);
  });

  testWidgets('деталі: LPN, потім полиця, потім підтвердження', (tester) async {
    final api = FakeTasksApi();
    await tester.pumpWidget(
      MaterialApp(home: TaskDetailScreen(repository: api, taskId: 7)),
    );
    await tester.pumpAndSettle();

    Finder confirm() => find.widgetWithText(FilledButton, 'Підтвердити крок');
    expect(tester.widget<FilledButton>(confirm()).onPressed, isNull);

    await tester.tap(find.text('Сканувати LPN'));
    await tester.pumpAndSettle();
    await _enterCode(tester, 'LPN-1');

    expect(api.acceptCalls, 1);
    expect(find.text('LPN прийнято'), findsOneWidget);
    expect(find.text('Сканувати полицю'), findsOneWidget);
    expect(tester.widget<FilledButton>(confirm()).onPressed, isNull);

    await tester.tap(find.text('Сканувати полицю'));
    await tester.pumpAndSettle();
    await _enterCode(tester, 'R1-1');

    expect(find.text('Полиця R1 · R1-1 підтверджена'), findsOneWidget);
    expect(tester.widget<FilledButton>(confirm()).onPressed, isNotNull);

    await tester.tap(confirm());
    await tester.pumpAndSettle();

    // Перший крок виконано - далі другий контейнер
    expect(find.text('Перенесіть контейнер LPN-2 на полицю R1-2'), findsOneWidget);
    expect(find.text('Сканувати LPN'), findsOneWidget);
  });

  testWidgets('деталі: чужий LPN показує помилку і не відкриває полицю',
      (tester) async {
    final api = FakeTasksApi();
    await tester.pumpWidget(
      MaterialApp(home: TaskDetailScreen(repository: api, taskId: 7)),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('Сканувати LPN'));
    await tester.pumpAndSettle();
    await _enterCode(tester, 'LPN-2');

    expect(find.textContaining('очікували LPN-1, відскановано LPN-2'), findsOneWidget);
    expect(find.text('Сканувати LPN'), findsOneWidget);
    expect(
      tester.widget<FilledButton>(find.widgetWithText(FilledButton, 'Підтвердити крок')).onPressed,
      isNull,
    );
  });

  testWidgets('деталі: останній крок показує екран виконаного завдання',
      (tester) async {
    final api = FakeTasksApi(
      task: _taskJson(steps: [
        _stepJson(
          id: 1,
          product: 'Коробка',
          lpn: 'LPN-1',
          shelf: 'R1-1',
          order: 0,
          lpnAccepted: true,
          shelfConfirmed: true,
        ),
      ]),
    );
    await tester.pumpWidget(
      MaterialApp(home: TaskDetailScreen(repository: api, taskId: 7)),
    );
    await tester.pumpAndSettle();

    // Обидва сканування вже були: продовжуємо з підтвердження
    expect(find.text('Сканувати LPN'), findsNothing);
    await tester.tap(find.widgetWithText(FilledButton, 'Підтвердити крок'));
    await tester.pumpAndSettle();

    expect(find.text('Завдання виконано'), findsOneWidget);
  });

  // ── Сканер ────────────────────────────────────────────────────────────────

  testWidgets('сканер: LPN → полиця → підтвердження → наступний крок',
      (tester) async {
    final api = FakeTasksApi();
    await tester.pumpWidget(MaterialApp(home: ScannerScreen(repository: api)));
    await _settle(tester);

    expect(find.text('Крок 1/3 · LPN LPN-1'), findsOneWidget);
    expect(find.text('Відскануйте LPN контейнера'), findsOneWidget);

    await tester.tap(find.text('Демо: правильний QR'));
    await _settle(tester);

    expect(find.text('Контейнер прийнято'), findsOneWidget);
    expect(api.acceptCalls, 1);

    await tester.tap(find.text('Сканувати полицю'));
    await _settle(tester);

    expect(find.text('Крок 2/3 · полиця R1 · R1-1'), findsOneWidget);

    await tester.tap(find.text('Демо: правильний QR'));
    await _settle(tester);

    expect(find.text('Полицю підтверджено'), findsOneWidget);
    expect(api.scanCalls, 1);

    await tester.tap(find.text('Підтвердити крок'));
    await _settle(tester);

    expect(find.text('Крок підтверджено'), findsOneWidget);

    await tester.tap(find.text('Наступний крок'));
    await _settle(tester);

    expect(find.text('Крок 1/3 · LPN LPN-2'), findsOneWidget);
  });

  testWidgets('сканер: інший LPN показує помилку з очікуваним кодом',
      (tester) async {
    await tester.pumpWidget(MaterialApp(home: ScannerScreen(repository: FakeTasksApi())));
    await _settle(tester);

    await tester.tap(find.text('Демо: інший QR'));
    await _settle(tester);

    expect(find.text('Контейнер не прийнято'), findsOneWidget);
    expect(find.text('Очікували'), findsOneWidget);
    expect(find.text('LPN-1'), findsOneWidget);
    expect(find.text('Відскановано'), findsOneWidget);
    expect(find.text('Сканувати ще раз'), findsOneWidget);
  });

  testWidgets('сканер продовжує перерваний крок з полиці', (tester) async {
    final api = FakeTasksApi(
      task: _taskJson(steps: [
        _stepJson(
          id: 1,
          product: 'Коробка',
          lpn: 'LPN-1',
          shelf: 'R1-1',
          order: 0,
          lpnAccepted: true,
        ),
      ]),
    );
    await tester.pumpWidget(MaterialApp(home: ScannerScreen(repository: api)));
    await _settle(tester);

    expect(find.text('Крок 2/3 · полиця R1 · R1-1'), findsOneWidget);
    expect(find.text('Відскануйте QR полиці'), findsOneWidget);
  });

  testWidgets('сканер: останній крок завершує завдання', (tester) async {
    final api = FakeTasksApi(
      task: _taskJson(steps: [
        _stepJson(
          id: 1,
          product: 'Коробка',
          lpn: 'LPN-1',
          shelf: 'R1-1',
          order: 0,
          lpnAccepted: true,
          shelfConfirmed: true,
        ),
      ]),
    );
    await tester.pumpWidget(MaterialApp(home: ScannerScreen(repository: api)));
    await _settle(tester);

    await tester.tap(find.text('Підтвердити крок'));
    await _settle(tester);

    expect(find.text('Завдання виконано'), findsOneWidget);
    expect(find.text('На головну'), findsOneWidget);
  });
}

class _EmptyTasksApi extends FakeTasksApi {
  @override
  Future<TaskPage> queue({
    List<TaskStatus>? statuses,
    int offset = 0,
    int limit = kTaskPageSize,
  }) async =>
      const TaskPage(items: [], total: 0);
}

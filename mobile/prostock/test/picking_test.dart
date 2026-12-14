import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:prostock/core/api_exception.dart';
import 'package:prostock/features/tasks/pick_quantity.dart';
import 'package:prostock/features/tasks/scanner_screen.dart';
import 'package:prostock/features/tasks/task_detail_screen.dart';
import 'package:prostock/features/tasks/task_models.dart';
import 'package:prostock/features/tasks/tasks_repository.dart';

const _at = '2026-12-14T10:00:00Z';

Map<String, dynamic> _pickStep({
  required int id,
  required String lpn,
  required String shelf,
  bool shelfConfirmed = false,
  bool lpnScanned = false,
}) {
  return {
    'step_id': id,
    'product_name': 'Лампа',
    'sku_code': 'EL-00$id',
    'planned_quantity': '6.000',
    'actual_quantity': '0.000',
    'target_shelf_id': 10 + id,
    'target_shelf_code': shelf,
    'target_shelf_qr': 'QR-$shelf',
    'target_rack_code': 'R1',
    'step_status': 'pending',
    'step_order': id,
    'lpn_container_id': id,
    'lpn_qr': lpn,
    'lpn_status': 'stored',
    'lpn_accepted_at': lpnScanned ? _at : null,
    'shelf_confirmed_at': shelfConfirmed ? _at : null,
  };
}

Map<String, dynamic> _pickTask(List<Map<String, dynamic>> steps) => {
      'task_id': 9,
      'task_type': 'picking',
      'outbound_order_id': 3,
      'warehouse_id': 1,
      'invoice_number': 'OUT-1',
      'task_status': 'in_progress',
      'priority': 1,
      'steps': steps,
    };

/// Фейк відбору, що поводиться як сервер: полиця → LPN → кількість.
class _FakePickingApi implements TasksApi {
  _FakePickingApi(this._json);

  final Map<String, dynamic> _json;
  final completed = <String?>[];
  var started = 0;

  List<Map<String, dynamic>> get _steps => (_json['steps'] as List).cast<Map<String, dynamic>>();

  Map<String, dynamic> _step(int id) => _steps.firstWhere((s) => s['step_id'] == id);

  WarehouseTask get _task => WarehouseTask.fromJson(_json);

  @override
  Future<TaskPage> queue({List<TaskStatus>? statuses, int offset = 0, int limit = kTaskPageSize}) async =>
      TaskPage(items: [_task], total: 1);

  @override
  Future<WarehouseTask> task(int taskId) async => _task;

  @override
  Future<WarehouseTask> start(int taskId) async {
    started++;
    _json['task_status'] = 'in_progress';
    return _task;
  }

  @override
  Future<LpnScanResult> acceptLpn(int taskId, int stepId, String qr) =>
      throw StateError('Для відбору LPN перевіряє /scan');

  @override
  Future<ScanResult> scan(int taskId, int stepId, String qr) async {
    final step = _step(stepId);
    if (step['shelf_confirmed_at'] == null) {
      if (qr != step['target_shelf_qr']) {
        throw const ApiException('Відскановано не ту полицю', statusCode: 409);
      }
      step['shelf_confirmed_at'] = _at;
    } else {
      if (qr != step['lpn_qr']) {
        throw const ApiException('Відскановано не той LPN-контейнер для цього кроку', statusCode: 409);
      }
      step['lpn_accepted_at'] = _at;
    }
    return ScanResult(
      shelfId: step['target_shelf_id'] as int,
      shelfCode: step['target_shelf_code'] as String,
      rackCode: 'R1',
      nextStepId: null,
    );
  }

  @override
  Future<WarehouseTask> completeStep(int taskId, int stepId, {String? actualQuantity}) async {
    completed.add(actualQuantity);
    final step = _step(stepId);
    step['step_status'] = 'completed';
    step['actual_quantity'] = actualQuantity ?? step['planned_quantity'];
    if (_steps.every((s) => s['step_status'] == 'completed')) {
      _json['task_status'] = 'completed';
    }
    return _task;
  }

  @override
  Future<List<ShelfInfo>> rackShelves(int warehouseId, String rackCode) async => const [];
}

Future<void> _settle(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 100));
}

Future<void> _enterCode(WidgetTester tester, String code) async {
  await tester.enterText(find.byType(TextField).last, code);
  await tester.tap(find.text('Перевірити'));
  await tester.pumpAndSettle();
}

void main() {
  test('крок відбору: спершу полиця, потім LPN, потім кількість', () {
    WarehouseTaskStep step({bool shelf = false, bool lpn = false}) =>
        WarehouseTask.fromJson(_pickTask([
          _pickStep(id: 1, lpn: 'LPN-1', shelf: 'R1-1', shelfConfirmed: shelf, lpnScanned: lpn),
        ])).steps.single;

    expect(step().isPicking, isTrue);
    expect(step().phase, StepPhase.shelf);
    expect(step(shelf: true).phase, StepPhase.lpn);
    expect(step(shelf: true, lpn: true).phase, StepPhase.confirm);
  });

  test('кількість відбору: від 0 до планової, кома як крапка', () {
    expect(validatePickQuantity('6', '6.000'), isNull);
    expect(validatePickQuantity('0', '6.000'), isNull);
    expect(validatePickQuantity('2,5', '6.000'), isNull);
    expect(validatePickQuantity('', '6.000'), 'Вкажіть кількість');
    expect(validatePickQuantity('7', '6.000'), 'Не більше 6 од. за кроком');
    expect(normalizeQuantity(' 2,5 '), '2.5');
    expect(formatQuantity('6.000'), '6');
  });

  test('нестача кроку - різниця планової й фактичної', () {
    final task = WarehouseTask.fromJson(_pickTask([
      {..._pickStep(id: 1, lpn: 'LPN-1', shelf: 'R1-1'), 'step_status': 'completed', 'actual_quantity': '4.000'},
      {..._pickStep(id: 2, lpn: 'LPN-2', shelf: 'R1-2'), 'step_status': 'completed', 'actual_quantity': '6.000'},
    ]));
    expect(task.steps.first.shortage, 2);
    expect(task.shortageSteps.map((s) => s.id), [1]);
  });

  testWidgets('сканер: полиця → LPN → фактична кількість з нестачею', (tester) async {
    final api = _FakePickingApi(_pickTask([
      _pickStep(id: 1, lpn: 'LPN-1', shelf: 'R1-1'),
      _pickStep(id: 2, lpn: 'LPN-2', shelf: 'R1-2'),
    ]));
    await tester.pumpWidget(MaterialApp(home: ScannerScreen(repository: api)));
    await _settle(tester);

    expect(find.text('Крок 1/3 · полиця R1 · R1-1'), findsOneWidget);
    expect(find.text('Відскануйте QR полиці'), findsOneWidget);
    expect(find.text('Лампа · взяти 6 од.'), findsOneWidget);

    await tester.tap(find.text('Демо: правильний QR'));
    await _settle(tester);
    expect(find.text('Полицю підтверджено'), findsOneWidget);

    await tester.tap(find.text('Сканувати LPN'));
    await _settle(tester);
    expect(find.text('Крок 2/3 · LPN LPN-1'), findsOneWidget);

    await tester.tap(find.text('Демо: правильний QR'));
    await _settle(tester);

    expect(find.text('Контейнер знайдено'), findsOneWidget);
    expect(find.text('Крок 3/3 · кількість'), findsOneWidget);
    final field = find.byKey(const Key('pick-quantity'));
    expect(tester.widget<TextField>(field).controller!.text, '6');

    await tester.enterText(field, '9');
    await _settle(tester);
    expect(find.text('Не більше 6 од. за кроком'), findsOneWidget);
    expect(
      tester.widget<FilledButton>(find.widgetWithText(FilledButton, 'Підтвердити відбір')).onPressed,
      isNull,
    );

    await tester.enterText(field, '4');
    await _settle(tester);
    expect(find.textContaining('Нестача 2 од.'), findsOneWidget);

    await tester.tap(find.text('Підтвердити відбір'));
    await _settle(tester);

    expect(api.completed, ['4']);
    expect(find.text('Товар відібрано з полиці'), findsOneWidget);
    expect(find.text('Лампа · 4 з 6 од. ← R1 · R1-1'), findsOneWidget);
    expect(find.text('Нестача 2 од.'), findsOneWidget);

    await tester.tap(find.text('Наступний крок'));
    await _settle(tester);
    expect(find.text('Крок 1/3 · полиця R1 · R1-2'), findsOneWidget);
  });

  testWidgets('сканер: LPN до полиці на відборі не приймається', (tester) async {
    final api = _FakePickingApi(_pickTask([_pickStep(id: 1, lpn: 'LPN-1', shelf: 'R1-1')]));
    await tester.pumpWidget(MaterialApp(home: ScannerScreen(repository: api)));
    await _settle(tester);

    await tester.tap(find.text('Демо: інший QR'));
    await _settle(tester);

    expect(find.text('Полицю не підтверджено'), findsOneWidget);
    expect(find.text('Відскановано не ту полицю'), findsOneWidget);
  });

  testWidgets('деталі: відбір повністю, нова кількість для кожного кроку', (tester) async {
    final api = _FakePickingApi(_pickTask([
      _pickStep(id: 1, lpn: 'LPN-1', shelf: 'R1-1'),
      _pickStep(id: 2, lpn: 'LPN-2', shelf: 'R1-2', shelfConfirmed: true, lpnScanned: true),
    ]));
    await tester.pumpWidget(MaterialApp(home: TaskDetailScreen(repository: api, taskId: 9)));
    await tester.pumpAndSettle();

    expect(find.text('Візьміть 6 од. з контейнера LPN-1 на полиці R1-1'), findsOneWidget);
    expect(find.text('Сканувати полицю'), findsOneWidget);

    await tester.tap(find.text('Сканувати полицю'));
    await tester.pumpAndSettle();
    await _enterCode(tester, 'QR-R1-1');
    expect(find.text('Сканувати LPN'), findsOneWidget);

    await tester.tap(find.text('Сканувати LPN'));
    await tester.pumpAndSettle();
    await _enterCode(tester, 'LPN-1');

    final field = find.byKey(const Key('pick-quantity'));
    expect(tester.widget<TextField>(field).controller!.text, '6');
    await tester.tap(find.text('Підтвердити відбір'));
    await tester.pumpAndSettle();
    expect(api.completed, ['6']);

    // Другий крок уже з обома сканами: одразу кількість, знову з плановою
    expect(find.text('Візьміть 6 од. з контейнера LPN-2 на полиці R1-2'), findsOneWidget);
    expect(tester.widget<TextField>(field).controller!.text, '6');
    await tester.enterText(field, '0');
    await tester.pumpAndSettle();
    await tester.tap(find.text('Підтвердити відбір'));
    await tester.pumpAndSettle();

    expect(api.completed, ['6', '0']);
    expect(find.text('Завдання виконано'), findsOneWidget);
    expect(find.textContaining('нестача в 1 з 2 кроків'), findsOneWidget);
  });
  testWidgets('сканер не підхоплює нове завдання, яке ще не взяли в роботу', (tester) async {
    final api = _FakePickingApi({
      ..._pickTask([_pickStep(id: 1, lpn: 'LPN-1', shelf: 'R1-1')]),
      'task_status': 'new',
    });
    await tester.pumpWidget(MaterialApp(home: ScannerScreen(repository: api)));
    await _settle(tester);

    expect(find.text('Немає активних завдань'), findsOneWidget);
    expect(find.textContaining('Крок 1/3'), findsNothing);
    expect(api.started, 0);
  });

  testWidgets('деталі: сканування з\'являється лише після «Взяти в роботу»', (tester) async {
    final api = _FakePickingApi({
      ..._pickTask([_pickStep(id: 1, lpn: 'LPN-1', shelf: 'R1-1')]),
      'task_status': 'new',
    });
    await tester.pumpWidget(MaterialApp(home: TaskDetailScreen(repository: api, taskId: 9)));
    await tester.pumpAndSettle();

    expect(find.text('Взяти в роботу'), findsOneWidget);
    expect(find.text('Сканувати полицю'), findsNothing);

    await tester.tap(find.text('Взяти в роботу'));
    await tester.pumpAndSettle();

    expect(api.started, 1);
    expect(find.text('Взяти в роботу'), findsNothing);
    expect(find.text('Сканувати полицю'), findsOneWidget);
  });
}

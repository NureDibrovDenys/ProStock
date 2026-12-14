import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:prostock/core/api_exception.dart';
import 'package:prostock/features/shelves/shelf_contents.dart';
import 'package:prostock/features/shelves/shelf_contents_screen.dart';

/// Відповідь бекенду `GET /warehouses/{id}/shelves/contents?qr=RR-1-3`.
Map<String, dynamic> _shelfJson({List<Map<String, dynamic>>? items, String status = 'active'}) => {
      'shelf_id': 3,
      'shelf_code': 'R-1-3',
      'rack_code': 'R-1',
      'qr': 'RR-1-3',
      'status': status,
      'inactive_reason': null,
      'volume_fill_percent': 100.0,
      'weight_fill_percent': 4.9,
      'used_weight_kg': 29.67,
      'max_weight_kg': 600.0,
      'items': items ??
          [
            {
              'stock_item_id': 1,
              'product_id': 7,
              'product_name': 'Саморізи по дереву 4×40, 200 шт',
              'sku_code': 'BLD-002',
              'quantity': '1.000',
              'package_type': 'box',
              'lpn_container_id': 67,
              'lpn_qr': 'LPN-0000067',
              'inbound_order_id': 16,
              'batch': 'БМ-001231',
            },
            {
              'stock_item_id': 2,
              'product_id': 8,
              'product_name': 'Старий залишок',
              'sku_code': 'OLD-1',
              'quantity': '5.000',
              'package_type': 'box',
              'lpn_container_id': null,
              'lpn_qr': null,
              'inbound_order_id': null,
              'batch': null,
            },
          ],
      'lpn_containers': [
        {'lpn_container_id': 67, 'qr': 'LPN-0000067', 'quantity': '1', 'status': 'stored'},
        {'lpn_container_id': 90, 'qr': 'LPN-0000090', 'quantity': '12', 'status': 'planned'},
      ],
    };

class _FakeShelves implements ShelvesApi {
  _FakeShelves(this.respond);

  final Future<ShelfContents> Function(String qr) respond;
  final requested = <String>[];

  @override
  Future<ShelfContents> contentsByQr(int warehouseId, String qr) {
    requested.add(qr);
    return respond(qr);
  }

  @override
  Future<ShelfContents> contentsById(int warehouseId, String rackCode, int shelfId) {
    final key = '$rackCode/$shelfId';
    requested.add(key);
    return respond(key);
  }
}

Widget _app(ShelvesApi api) => MaterialApp(
      home: ShelfContentsScreen(api: api, warehouseId: 1, qr: 'RR-1-3'),
    );

void main() {
  test('модель: партія з номером накладної, LPN «очікують» без розміщених', () {
    final shelf = ShelfContents.fromJson(_shelfJson());

    expect(shelf.location, 'R-1-3');
    expect(shelf.items.first.batch, 'БМ-001231');
    expect(shelf.items.first.inboundNumber, 'ПН-000016');
    expect(shelf.items.first.packageLabel, 'Коробка');
    expect(shelf.items.last.inboundNumber, isNull);
    expect([for (final lpn in shelf.pending) lpn.qr], ['LPN-0000090']);
  });

  test('модель: стелаж додається до коду полиці, якщо його там немає', () {
    final shelf = ShelfContents.fromJson({
      ..._shelfJson(items: const []),
      'rack_code': 'A',
      'shelf_code': '3',
    });

    expect(shelf.location, 'A · 3');
  });

  testWidgets('екран показує товари з партією, LPN і заповненість', (tester) async {
    // Висока «сторінка», щоб ListView збудував усі рядки
    tester.view.physicalSize = const Size(800, 2000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final api = _FakeShelves((_) async => ShelfContents.fromJson(_shelfJson()));
    await tester.pumpWidget(_app(api));
    await tester.pumpAndSettle();

    expect(api.requested, ['RR-1-3']);
    expect(find.text('Полиця R-1-3'), findsWidgets);
    expect(find.text('Активна'), findsOneWidget);
    expect(find.text('Саморізи по дереву 4×40, 200 шт'), findsOneWidget);
    expect(find.text('SKU BLD-002 · Коробка'), findsOneWidget);
    expect(find.text('БМ-001231 · ПН-000016'), findsOneWidget);
    expect(find.text('LPN-0000067'), findsOneWidget);
    expect(find.text('5% · 29,67 / 600 кг'), findsOneWidget);
    expect(find.text('Очікують розміщення · 1'), findsOneWidget);
    expect(find.text('LPN-0000090'), findsOneWidget);
  });

  testWidgets('порожня полиця', (tester) async {
    final api = _FakeShelves(
      (_) async => ShelfContents.fromJson({..._shelfJson(items: const []), 'lpn_containers': const []}),
    );
    await tester.pumpWidget(_app(api));
    await tester.pumpAndSettle();

    expect(find.text('На цій полиці зараз порожньо.'), findsOneWidget);
  });

  testWidgets('невідомий QR - повідомлення сервера і повтор', (tester) async {
    var calls = 0;
    final api = _FakeShelves((qr) async {
      calls++;
      if (calls == 1) {
        throw const ApiException('Полицю з QR-кодом «RR-1-3» на цьому складі не знайдено', statusCode: 404);
      }
      return ShelfContents.fromJson(_shelfJson());
    });
    await tester.pumpWidget(_app(api));
    await tester.pumpAndSettle();

    expect(find.text('Полицю з QR-кодом «RR-1-3» на цьому складі не знайдено'), findsOneWidget);
    expect(find.text('Відскановано: RR-1-3'), findsOneWidget);

    await tester.tap(find.text('Спробувати ще раз'));
    await tester.pumpAndSettle();

    expect(find.text('LPN-0000067'), findsOneWidget);
  });

  testWidgets('полиця зі списку стелажа завантажується за id, без QR', (tester) async {
    final api = _FakeShelves((_) async => ShelfContents.fromJson(_shelfJson()));
    await tester.pumpWidget(
      MaterialApp(
        home: ShelfContentsScreen(api: api, warehouseId: 1, rackCode: 'R-1', shelfId: 3),
      ),
    );
    await tester.pumpAndSettle();

    expect(api.requested, ['R-1/3']);
    expect(find.text('Полиця R-1-3'), findsWidgets);
    expect(find.text('LPN-0000067'), findsOneWidget);
  });
}

import 'package:dio/dio.dart';

import '../../core/api_client.dart';
import '../../core/api_exception.dart';

/// Розташування полиці для підпису: «R-5 · 4». Якщо код полиці вже містить
/// стелаж («R-1-2»), стелаж не дублюється. Межа після коду стелажа обов'язкова,
/// щоб «R-21-1» не вважалась полицею стелажа «R-2».
String shelfLocation(String? rackCode, String shelfCode) {
  final rack = rackCode;
  if (rack == null || rack.isEmpty) return shelfCode;
  final shelf = shelfCode.toLowerCase();
  final includesRack = shelf == rack.toLowerCase() ||
      (shelf.startsWith(rack.toLowerCase()) &&
          shelf.length > rack.length &&
          '-_./ '.contains(shelf[rack.length]));
  return includesRack ? shelfCode : '$rack · $shelfCode';
}

/// Позиція залишку на полиці: один LPN або старий залишок без контейнера.
class ShelfItem {
  const ShelfItem({
    required this.productName,
    required this.skuCode,
    required this.quantity,
    required this.packageType,
    this.lpnQr,
    this.batch,
    this.inboundOrderId,
  });

  factory ShelfItem.fromJson(Map<String, dynamic> json) => ShelfItem(
        productName: json['product_name'] as String,
        skuCode: json['sku_code'] as String,
        quantity: _number(json['quantity']),
        packageType: json['package_type'] as String? ?? '',
        lpnQr: json['lpn_qr'] as String?,
        batch: json['batch'] as String?,
        inboundOrderId: json['inbound_order_id'] as int?,
      );

  final String productName;
  final String skuCode;
  final num quantity;
  final String packageType;
  final String? lpnQr;

  String get packageLabel => switch (packageType) {
        'box' => 'Коробка',
        'pallet' => 'Палета',
        _ => packageType,
      };

  /// Партія - номер документа постачальника з прихідної накладної.
  final String? batch;
  final int? inboundOrderId;

  /// Наш номер прихідної накладної, як у вебі: «ПН-000016».
  String? get inboundNumber =>
      inboundOrderId == null ? null : 'ПН-${inboundOrderId.toString().padLeft(6, '0')}';
}

/// LPN, під який місце на полиці зарезервоване, але товар ще не розміщено.
class PendingLpn {
  const PendingLpn({required this.qr, required this.status, this.quantity});

  factory PendingLpn.fromJson(Map<String, dynamic> json) => PendingLpn(
        qr: json['qr'] as String,
        status: json['status'] as String,
        quantity: json['quantity'] == null ? null : _number(json['quantity']),
      );

  final String qr;
  final String status;
  final num? quantity;

  String get statusLabel => switch (status) {
        'planned' => 'очікує',
        'received' => 'прийнято, несуть на полицю',
        _ => status,
      };
}

/// Відповідь `GET /warehouses/{id}/shelves/contents?qr=…`.
class ShelfContents {
  const ShelfContents({
    required this.shelfId,
    required this.shelfCode,
    required this.rackCode,
    required this.isActive,
    required this.volumeFillPercent,
    required this.weightFillPercent,
    required this.usedWeightKg,
    required this.maxWeightKg,
    required this.items,
    required this.pending,
  });

  factory ShelfContents.fromJson(Map<String, dynamic> json) => ShelfContents(
        shelfId: json['shelf_id'] as int,
        shelfCode: json['shelf_code'] as String,
        rackCode: json['rack_code'] as String?,
        isActive: (json['status'] as String? ?? 'active') != 'inactive',
        volumeFillPercent: _number(json['volume_fill_percent']).toDouble(),
        weightFillPercent: _number(json['weight_fill_percent']).toDouble(),
        usedWeightKg: _number(json['used_weight_kg']).toDouble(),
        maxWeightKg: _number(json['max_weight_kg']).toDouble(),
        items: [
          for (final item in json['items'] as List<dynamic>? ?? const [])
            ShelfItem.fromJson(item as Map<String, dynamic>),
        ],
        // Фактичний залишок - у items; тут лише контейнери, що ще не на полиці
        pending: [
          for (final lpn in json['lpn_containers'] as List<dynamic>? ?? const [])
            if ((lpn as Map<String, dynamic>)['status'] != 'stored') PendingLpn.fromJson(lpn),
        ],
      );

  final int shelfId;
  final String shelfCode;
  final String? rackCode;
  final bool isActive;
  final double volumeFillPercent;
  final double weightFillPercent;
  final double usedWeightKg;
  final double maxWeightKg;
  final List<ShelfItem> items;
  final List<PendingLpn> pending;

  /// «A · 3», а якщо код полиці вже містить стелаж («R-1-2») - лише код.
  String get location => shelfLocation(rackCode, shelfCode);

  bool get isEmpty => items.isEmpty && pending.isEmpty;
}

num _number(Object? value) => switch (value) {
      num n => n,
      String s => num.tryParse(s) ?? 0,
      _ => 0,
    };

/// Контракт для екрана - у тестах його підміняє фейк.
abstract interface class ShelvesApi {
  /// Полиця за відсканованим QR етикетки.
  Future<ShelfContents> contentsByQr(int warehouseId, String qr);

  /// Полиця, обрана в списку стелажа (екран кроку завдання).
  Future<ShelfContents> contentsById(int warehouseId, String rackCode, int shelfId);
}

class ShelvesRepository implements ShelvesApi {
  ShelvesRepository(this._api);

  final ApiClient _api;

  @override
  Future<ShelfContents> contentsByQr(int warehouseId, String qr) async {
    try {
      final response = await _api.dio.get<Map<String, dynamic>>(
        '/warehouses/$warehouseId/shelves/contents',
        queryParameters: {'qr': qr.trim()},
      );
      return ShelfContents.fromJson(response.data!);
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }

  @override
  Future<ShelfContents> contentsById(int warehouseId, String rackCode, int shelfId) async {
    try {
      final rack = Uri.encodeComponent(rackCode);
      final response = await _api.dio.get<Map<String, dynamic>>(
        '/warehouses/$warehouseId/racks/$rack/shelves/$shelfId/contents',
      );
      return ShelfContents.fromJson(response.data!);
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }
}

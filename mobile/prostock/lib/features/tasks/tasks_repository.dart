import 'package:dio/dio.dart';

import '../../core/api_client.dart';
import '../../core/api_exception.dart';
import 'task_models.dart';

/// Контракт API завдань - його реалізує [TasksRepository], у тестах - фейк.
abstract interface class TasksApi {
  /// Сторінка черги. Без [statuses] - лише активні завдання (не виконані й не скасовані).
  Future<TaskPage> queue({
    List<TaskStatus>? statuses,
    int offset = 0,
    int limit = kTaskPageSize,
  });

  /// Повне завдання з кроками (у черзі кроків немає).
  Future<WarehouseTask> task(int taskId);

  Future<WarehouseTask> start(int taskId);

  /// Перше сканування кроку: LPN-контейнер.
  Future<LpnScanResult> acceptLpn(int taskId, int stepId, String qr);

  /// Друге сканування кроку: QR цільової полиці.
  Future<ScanResult> scan(int taskId, int stepId, String qr);

  /// [actualQuantity] - для відбору: скільки фактично взято (0..планова).
  Future<WarehouseTask> completeStep(int taskId, int stepId, {String? actualQuantity});

  /// Полиці стелажа із заповненістю — список біля цільової полиці.
  Future<List<ShelfInfo>> rackShelves(int warehouseId, String rackCode);
}

const kTaskPageSize = 20;

/// Запити до `/api/v1/tasks`.
class TasksRepository implements TasksApi {
  TasksRepository(this._api);

  final ApiClient _api;

  /// Черга: власні завдання комірника та загальна черга складу.
  @override
  Future<TaskPage> queue({
    List<TaskStatus>? statuses,
    int offset = 0,
    int limit = kTaskPageSize,
  }) async {
    try {
      final response = await _api.dio.get<Map<String, dynamic>>(
        '/tasks',
        queryParameters: {
          if (statuses != null && statuses.isNotEmpty)
            'task_status': [for (final status in statuses) status.apiValue],
          'limit': limit,
          'offset': offset,
        },
        options: Options(listFormat: ListFormat.multi),
      );
      final items = response.data?['items'] as List<dynamic>? ?? [];
      return TaskPage(
        items: items
            .map((item) => WarehouseTask.fromJson(item as Map<String, dynamic>))
            .toList(),
        total: response.data?['total'] as int? ?? items.length,
      );
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }

  @override
  Future<WarehouseTask> task(int taskId) async {
    try {
      final response = await _api.dio.get<Map<String, dynamic>>(
        '/tasks/$taskId',
      );
      return WarehouseTask.fromJson(response.data!);
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }

  /// Комірник бере завдання в роботу.
  @override
  Future<WarehouseTask> start(int taskId) async {
    try {
      final response = await _api.dio.post<Map<String, dynamic>>(
        '/tasks/$taskId/start',
      );
      return WarehouseTask.fromJson(response.data!);
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }

  /// Приймає LPN кроку; сервер перевіряє, що це саме контейнер цього кроку.
  @override
  Future<LpnScanResult> acceptLpn(int taskId, int stepId, String qr) async {
    try {
      final response = await _api.dio.post<Map<String, dynamic>>(
        '/tasks/$taskId/steps/$stepId/lpn',
        data: {'qr': qr},
      );
      return LpnScanResult.fromJson(response.data!);
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }

  /// Перевіряє QR полиці для кроку (лише після LPN).
  @override
  Future<ScanResult> scan(int taskId, int stepId, String qr) async {
    try {
      final response = await _api.dio.post<Map<String, dynamic>>(
        '/tasks/$taskId/steps/$stepId/scan',
        data: {'qr': qr},
      );
      return ScanResult.fromJson(response.data!);
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }

  /// Підтверджує крок; коли всі кроки виконані - завдання стає completed.
  @override
  Future<WarehouseTask> completeStep(int taskId, int stepId, {String? actualQuantity}) async {
    try {
      final response = await _api.dio.post<Map<String, dynamic>>(
        '/tasks/$taskId/steps/$stepId/complete',
        data: actualQuantity == null
            ? const <String, dynamic>{}
            : <String, dynamic>{'actual_quantity': actualQuantity},
      );
      return WarehouseTask.fromJson(response.data!);
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }

  /// Полиці стелажа із заповненістю — список біля цільової полиці.
  @override
  Future<List<ShelfInfo>> rackShelves(int warehouseId, String rackCode) async {
    try {
      final response = await _api.dio.get<List<dynamic>>(
        '/warehouses/$warehouseId/racks/$rackCode/shelves',
      );
      return (response.data ?? [])
          .map((item) => ShelfInfo.fromJson(item as Map<String, dynamic>))
          .toList();
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }
}

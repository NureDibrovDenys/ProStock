import 'package:dio/dio.dart';

import '../../core/api_client.dart';
import '../../core/api_exception.dart';
import 'task_models.dart';

/// Контракт API завдань - його реалізує [TasksRepository], у тестах - фейк.
abstract interface class TasksApi {
  Future<List<WarehouseTask>> queue();

  Future<WarehouseTask> task(int taskId);

  Future<WarehouseTask> start(int taskId);

  Future<ScanResult> scan(int taskId, int stepId, String qr);

  Future<WarehouseTask> completeStep(int taskId, int stepId);

  Future<List<LpnContainer>> lpnContainers(int orderId);

  Future<List<ShelfInfo>> rackShelves(int warehouseId, String rackCode);
}

/// Запити до `/api/v1/tasks`.
class TasksRepository implements TasksApi {
  TasksRepository(this._api);

  final ApiClient _api;

  /// Черга: власні завдання комірника та загальна черга складу.
  @override
  Future<List<WarehouseTask>> queue() async {
    try {
      final response = await _api.dio.get<Map<String, dynamic>>('/tasks');
      final items = response.data?['items'] as List<dynamic>? ?? [];
      return items
          .map((item) => WarehouseTask.fromJson(item as Map<String, dynamic>))
          .toList();
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }

  @override
  Future<WarehouseTask> task(int taskId) async {
    try {
      final response =
          await _api.dio.get<Map<String, dynamic>>('/tasks/$taskId');
      return WarehouseTask.fromJson(response.data!);
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }

  /// Комірник бере завдання в роботу.
  @override
  Future<WarehouseTask> start(int taskId) async {
    try {
      final response =
          await _api.dio.post<Map<String, dynamic>>('/tasks/$taskId/start');
      return WarehouseTask.fromJson(response.data!);
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }

  /// Перевіряє QR полиці для кроку.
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
  Future<WarehouseTask> completeStep(int taskId, int stepId) async {
    try {
      final response = await _api.dio.post<Map<String, dynamic>>(
        '/tasks/$taskId/steps/$stepId/complete',
        data: const <String, dynamic>{},
      );
      return WarehouseTask.fromJson(response.data!);
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    }
  }

  /// LPN-контейнери накладної для фази сканування контейнера.
  @override
  Future<List<LpnContainer>> lpnContainers(int orderId) async {
    try {
      final response = await _api.dio.get<List<dynamic>>(
        '/inbound-orders/$orderId/lpn-containers',
      );
      return (response.data ?? [])
          .map((item) => LpnContainer.fromJson(item as Map<String, dynamic>))
          .toList();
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

/// Моделі завдань комірника (відповіді `/api/v1/tasks`).
library;

enum TaskType { putaway, picking }

TaskType parseTaskType(String value) => switch (value) {
      'picking' => TaskType.picking,
      _ => TaskType.putaway,
    };

extension TaskTypeLabel on TaskType {
  String get label => switch (this) {
        TaskType.putaway => 'Приймання',
        TaskType.picking => 'Комплектування',
      };
}

enum TaskStatus { queued, assigned, inProgress, completed, canceled }

TaskStatus parseTaskStatus(String value) => switch (value) {
      'new' => TaskStatus.queued,
      'assigned' => TaskStatus.assigned,
      'in_progress' => TaskStatus.inProgress,
      'completed' => TaskStatus.completed,
      'canceled' => TaskStatus.canceled,
      _ => TaskStatus.queued,
    };

extension TaskStatusLabel on TaskStatus {
  String get label => switch (this) {
        TaskStatus.queued => 'Створено',
        TaskStatus.assigned => 'Призначено',
        TaskStatus.inProgress => 'В процесі',
        TaskStatus.completed => 'Виконано',
        TaskStatus.canceled => 'Скасовано',
      };

  /// Значення статусу в API (`task_status`).
  String get apiValue => switch (this) {
        TaskStatus.queued => 'new',
        TaskStatus.assigned => 'assigned',
        TaskStatus.inProgress => 'in_progress',
        TaskStatus.completed => 'completed',
        TaskStatus.canceled => 'canceled',
      };

  bool get isFinished => this == TaskStatus.completed || this == TaskStatus.canceled;
}

enum TaskStepStatus { pending, completed, canceled }

TaskStepStatus parseStepStatus(String value) => switch (value) {
      'completed' => TaskStepStatus.completed,
      'canceled' => TaskStepStatus.canceled,
      _ => TaskStepStatus.pending,
    };

/// Де зараз LPN-контейнер кроку.
enum LpnStatus { planned, received, stored, canceled }

LpnStatus? parseLpnStatus(String? value) => switch (value) {
      'planned' => LpnStatus.planned,
      'received' => LpnStatus.received,
      'stored' => LpnStatus.stored,
      'canceled' => LpnStatus.canceled,
      _ => null,
    };

/// Фаза кроку з LPN: спершу контейнер, потім полиця, потім підтвердження.
enum StepPhase { lpn, shelf, confirm, done }

/// Один крок розміщення: один LPN-контейнер, його товар, кількість і цільова полиця.
class WarehouseTaskStep {
  const WarehouseTaskStep({
    required this.id,
    required this.productName,
    required this.skuCode,
    required this.plannedQuantity,
    required this.actualQuantity,
    required this.targetShelfId,
    required this.status,
    required this.order,
    this.packageType = '',
    this.targetShelfCode,
    this.targetShelfQr,
    this.targetRackCode,
    this.lpnContainerId,
    this.lpnQr,
    this.lpnStatus,
    this.lpnAcceptedAt,
    this.shelfConfirmedAt,
  });

  factory WarehouseTaskStep.fromJson(Map<String, dynamic> json) {
    return WarehouseTaskStep(
      id: json['step_id'] as int,
      productName: json['product_name'] as String? ?? '',
      skuCode: json['sku_code'] as String? ?? '',
      plannedQuantity: json['planned_quantity']?.toString() ?? '0',
      actualQuantity: json['actual_quantity']?.toString() ?? '0',
      targetShelfId: json['target_shelf_id'] as int?,
      status: parseStepStatus(json['step_status'] as String? ?? 'pending'),
      order: json['step_order'] as int? ?? 0,
      packageType: json['package_type'] as String? ?? '',
      targetShelfCode: json['target_shelf_code'] as String?,
      targetShelfQr: json['target_shelf_qr'] as String?,
      targetRackCode: json['target_rack_code'] as String?,
      lpnContainerId: json['lpn_container_id'] as int?,
      lpnQr: json['lpn_qr'] as String?,
      lpnStatus: parseLpnStatus(json['lpn_status'] as String?),
      lpnAcceptedAt: DateTime.tryParse(json['lpn_accepted_at'] as String? ?? ''),
      shelfConfirmedAt: DateTime.tryParse(json['shelf_confirmed_at'] as String? ?? ''),
    );
  }

  final int id;
  final String productName;
  final String skuCode;
  final String plannedQuantity;
  final String actualQuantity;
  final int? targetShelfId;
  final String packageType;
  final String? targetShelfCode;
  final String? targetShelfQr;
  final String? targetRackCode;
  final TaskStepStatus status;
  final int? lpnContainerId;
  final String? lpnQr;
  final LpnStatus? lpnStatus;

  /// Коли комірник відсканував LPN кроку.
  final DateTime? lpnAcceptedAt;

  /// Коли комірник відсканував QR цільової полиці.
  final DateTime? shelfConfirmedAt;

  /// Порядок виконання, який порахував бекенд (ABC + відстань до входу).
  final int order;

  bool get isPending => status == TaskStepStatus.pending;

  bool get hasLpn => lpnContainerId != null;

  /// З якої фази продовжувати крок (стан зберігається на сервері).
  StepPhase get phase {
    if (!isPending) return StepPhase.done;
    if (hasLpn && lpnAcceptedAt == null) return StepPhase.lpn;
    if (shelfConfirmedAt == null) return StepPhase.shelf;
    return StepPhase.confirm;
  }

  WarehouseTaskStep copyWith({
    DateTime? lpnAcceptedAt,
    DateTime? shelfConfirmedAt,
    LpnStatus? lpnStatus,
  }) {
    return WarehouseTaskStep(
      id: id,
      productName: productName,
      skuCode: skuCode,
      plannedQuantity: plannedQuantity,
      actualQuantity: actualQuantity,
      targetShelfId: targetShelfId,
      status: status,
      order: order,
      packageType: packageType,
      targetShelfCode: targetShelfCode,
      targetShelfQr: targetShelfQr,
      targetRackCode: targetRackCode,
      lpnContainerId: lpnContainerId,
      lpnQr: lpnQr,
      lpnStatus: lpnStatus ?? this.lpnStatus,
      lpnAcceptedAt: lpnAcceptedAt ?? this.lpnAcceptedAt,
      shelfConfirmedAt: shelfConfirmedAt ?? this.shelfConfirmedAt,
    );
  }
}

/// Завдання комірника з кроками.
class WarehouseTask {
  const WarehouseTask({
    required this.id,
    required this.invoiceNumber,
    required this.status,
    required this.priority,
    required this.steps,
    this.type = TaskType.putaway,
    this.createdAt,
    this.inboundOrderId = 0,
    this.warehouseId = 0,
    this.startedAt,
    this.completedAt,
    this.queueTotalSteps,
    this.queueDoneSteps,
  });

  factory WarehouseTask.fromJson(Map<String, dynamic> json) {
    final steps = (json['steps'] as List<dynamic>? ?? [])
        .map((item) => WarehouseTaskStep.fromJson(item as Map<String, dynamic>))
        .toList()
      ..sort((a, b) => a.order.compareTo(b.order));

    return WarehouseTask(
      // Черга (`GET /tasks`) віддає лише лічильники кроків, без самих кроків
      queueTotalSteps: json['total_steps'] as int?,
      queueDoneSteps: json['completed_steps'] as int?,
      id: json['task_id'] as int,
      invoiceNumber: json['invoice_number'] as String? ?? '',
      status: parseTaskStatus(json['task_status'] as String? ?? 'new'),
      priority: json['priority'] as int? ?? 1,
      steps: steps,
      type: parseTaskType(json['task_type'] as String? ?? 'putaway'),
      createdAt: DateTime.tryParse(json['created_at'] as String? ?? ''),
      inboundOrderId: json['inbound_order_id'] as int? ?? 0,
      warehouseId: json['warehouse_id'] as int? ?? 0,
      startedAt: DateTime.tryParse(json['started_at'] as String? ?? ''),
      completedAt: DateTime.tryParse(json['completed_at'] as String? ?? ''),
    );
  }

  final int id;
  final String invoiceNumber;
  final TaskStatus status;
  final TaskType type;
  final DateTime? createdAt;
  final DateTime? startedAt;
  final DateTime? completedAt;
  final int inboundOrderId;
  final int warehouseId;
  final int priority;
  final List<WarehouseTaskStep> steps;
  /// Лічильники з черги, де самих кроків немає.
  final int? queueTotalSteps;
  final int? queueDoneSteps;

  int get totalSteps => steps.isNotEmpty ? steps.length : queueTotalSteps ?? 0;

  int get completedSteps => steps.isNotEmpty
      ? steps.where((step) => step.status == TaskStepStatus.completed).length
      : queueDoneSteps ?? 0;

  double get progress => totalSteps == 0 ? 0 : completedSteps / totalSteps;

  /// Те саме завдання з оновленим кроком (після сканування LPN чи полиці).
  WarehouseTask withStep(WarehouseTaskStep updated) {
    return WarehouseTask(
      id: id,
      invoiceNumber: invoiceNumber,
      status: status == TaskStatus.queued || status == TaskStatus.assigned
          ? TaskStatus.inProgress
          : status,
      priority: priority,
      steps: [for (final step in steps) step.id == updated.id ? updated : step],
      type: type,
      createdAt: createdAt,
      inboundOrderId: inboundOrderId,
      warehouseId: warehouseId,
      startedAt: startedAt,
      completedAt: completedAt,
    );
  }

  /// Пріоритет 1–100 у вигляді 5 крапок, як у макеті.
  int get priorityDots =>
      priority <= 5 ? priority.clamp(1, 5) : (priority / 20).ceil().clamp(1, 5);

  String get createdLabel {
    final created = createdAt;
    if (created == null) return '';
    final local = created.toLocal();
    final now = DateTime.now();
    final time =
        '${local.hour.toString().padLeft(2, '0')}:${local.minute.toString().padLeft(2, '0')}';
    final today = DateTime(now.year, now.month, now.day);
    final day = DateTime(local.year, local.month, local.day);
    if (day == today) return 'Створено $time';
    if (day == today.subtract(const Duration(days: 1))) return 'Вчора, $time';
    return '${local.day.toString().padLeft(2, '0')}.${local.month.toString().padLeft(2, '0')}, $time';
  }

  /// Перший невиконаний крок - саме з ним працює комірник.
  WarehouseTaskStep? get currentStep {
    for (final step in steps) {
      if (step.isPending) return step;
    }
    return null;
  }
}

/// Результат перевірки сканованого QR.
class ScanResult {
  const ScanResult({
    required this.shelfId,
    required this.shelfCode,
    required this.rackCode,
    required this.nextStepId,
  });

  factory ScanResult.fromJson(Map<String, dynamic> json) {
    return ScanResult(
      shelfId: json['shelf_id'] as int,
      shelfCode: json['shelf_code'] as String? ?? '',
      rackCode: json['rack_code'] as String? ?? '',
      nextStepId: json['next_step_id'] as int?,
    );
  }

  final int shelfId;
  final String shelfCode;
  final String rackCode;
  final int? nextStepId;
}

/// LPN прийнято (`POST /tasks/{id}/steps/{id}/lpn`): що в контейнері і куди нести.
class LpnScanResult {
  const LpnScanResult({
    required this.stepId,
    required this.lpnQr,
    required this.lpnStatus,
    required this.acceptedAt,
    required this.productName,
    required this.plannedQuantity,
    this.targetShelfCode,
    this.targetRackCode,
  });

  factory LpnScanResult.fromJson(Map<String, dynamic> json) {
    return LpnScanResult(
      stepId: json['step_id'] as int,
      lpnQr: json['lpn_qr'] as String? ?? '',
      lpnStatus: parseLpnStatus(json['lpn_status'] as String?) ?? LpnStatus.received,
      acceptedAt: DateTime.tryParse(json['lpn_accepted_at'] as String? ?? '') ?? DateTime.now(),
      productName: json['product_name'] as String? ?? '',
      plannedQuantity: json['planned_quantity']?.toString() ?? '0',
      targetShelfCode: json['target_shelf_code'] as String?,
      targetRackCode: json['target_rack_code'] as String?,
    );
  }

  final int stepId;
  final String lpnQr;
  final LpnStatus lpnStatus;
  final DateTime acceptedAt;
  final String productName;
  final String plannedQuantity;
  final String? targetShelfCode;
  final String? targetRackCode;
}

/// Сторінка черги завдань.
class TaskPage {
  const TaskPage({required this.items, required this.total});

  final List<WarehouseTask> items;
  final int total;
}

/// Полиця стелажа з заповненістю (для списку біля цілі).
class ShelfInfo {
  const ShelfInfo({
    required this.id,
    required this.code,
    required this.isOccupied,
    required this.fillPercent,
  });

  factory ShelfInfo.fromJson(Map<String, dynamic> json) {
    final volume = (json['volume_fill_percent'] as num?)?.toDouble() ?? 0;
    final weight = (json['weight_fill_percent'] as num?)?.toDouble() ?? 0;
    return ShelfInfo(
      id: json['shelf_id'] as int,
      code: json['shelf_code'] as String? ?? '',
      isOccupied: json['is_occupied'] as bool? ?? false,
      fillPercent: volume > weight ? volume : weight,
    );
  }

  final int id;
  final String code;
  final bool isOccupied;
  final double fillPercent;
}

/// Позиція товару на полиці (відповідь `/api/v1/scan/lookup`).
class ShelfStockItem {
  const ShelfStockItem({
    required this.productId,
    required this.productName,
    required this.skuCode,
    required this.packageType,
    required this.unitOfMeasure,
    required this.quantity,
  });

  factory ShelfStockItem.fromJson(Map<String, dynamic> json) {
    return ShelfStockItem(
      productId: json['product_id'] as int,
      productName: json['product_name'] as String? ?? '',
      skuCode: json['sku_code'] as String? ?? '',
      packageType: json['package_type'] as String? ?? '',
      unitOfMeasure: json['unit_of_measure'] as String? ?? '',
      quantity: json['quantity']?.toString() ?? '0',
    );
  }

  final int productId;
  final String productName;
  final String skuCode;
  final String packageType;
  final String unitOfMeasure;
  final String quantity;
}

/// LPN-контейнер, що зберігається на полиці.
class ShelfLpnItem {
  const ShelfLpnItem({
    required this.id,
    required this.qr,
    required this.status,
    this.productId,
    this.productName = '',
    this.skuCode = '',
    this.packageType = '',
    this.quantity = '0',
  });

  factory ShelfLpnItem.fromJson(Map<String, dynamic> json) {
    return ShelfLpnItem(
      id: json['lpn_container_id'] as int,
      qr: json['qr'] as String? ?? '',
      status: parseLpnStatus(json['status'] as String?) ?? LpnStatus.stored,
      productId: json['product_id'] as int?,
      productName: json['product_name'] as String? ?? '',
      skuCode: json['sku_code'] as String? ?? '',
      packageType: json['package_type'] as String? ?? '',
      quantity: json['quantity']?.toString() ?? '0',
    );
  }

  final int id;
  final String qr;
  final LpnStatus status;
  final int? productId;
  final String productName;
  final String skuCode;
  final String packageType;
  final String quantity;
}

/// Картка полиці за QR (`/api/v1/scan/lookup`).
class ShelfLookup {
  const ShelfLookup({
    required this.shelfId,
    required this.warehouseId,
    required this.rackCode,
    required this.shelfCode,
    required this.qr,
    required this.status,
    this.inactiveReason,
    this.volumeFillPercent = 0,
    this.weightFillPercent = 0,
    this.usedVolumeM3 = 0,
    this.totalVolumeM3 = 0,
    this.usedWeightKg = 0,
    this.maxWeightKg = 0,
    this.items = const [],
    this.lpns = const [],
  });

  factory ShelfLookup.fromJson(Map<String, dynamic> json) {
    return ShelfLookup(
      shelfId: json['shelf_id'] as int,
      warehouseId: json['warehouse_id'] as int,
      rackCode: json['rack_code'] as String? ?? '',
      shelfCode: json['shelf_code'] as String? ?? '',
      qr: json['qr'] as String? ?? '',
      status: json['status'] as String? ?? 'active',
      inactiveReason: json['inactive_reason'] as String?,
      volumeFillPercent: (json['volume_fill_percent'] as num?)?.toDouble() ?? 0,
      weightFillPercent: (json['weight_fill_percent'] as num?)?.toDouble() ?? 0,
      usedVolumeM3: (json['used_volume_m3'] as num?)?.toDouble() ?? 0,
      totalVolumeM3: (json['total_volume_m3'] as num?)?.toDouble() ?? 0,
      usedWeightKg: (json['used_weight_kg'] as num?)?.toDouble() ?? 0,
      maxWeightKg: (json['max_weight_kg'] as num?)?.toDouble() ?? 0,
      items: (json['items'] as List<dynamic>? ?? [])
          .map((e) => ShelfStockItem.fromJson(e as Map<String, dynamic>))
          .toList(),
      lpns: (json['lpns'] as List<dynamic>? ?? [])
          .map((e) => ShelfLpnItem.fromJson(e as Map<String, dynamic>))
          .toList(),
    );
  }

  final int shelfId;
  final int warehouseId;
  final String rackCode;
  final String shelfCode;
  final String qr;
  final String status;
  final String? inactiveReason;
  final double volumeFillPercent;
  final double weightFillPercent;
  final double usedVolumeM3;
  final double totalVolumeM3;
  final double usedWeightKg;
  final double maxWeightKg;
  final List<ShelfStockItem> items;
  final List<ShelfLpnItem> lpns;
}

/// Картка LPN-контейнера за QR (`/api/v1/scan/lookup`).
class LpnLookup {
  const LpnLookup({
    required this.id,
    required this.warehouseId,
    required this.qr,
    required this.status,
    this.productId,
    this.productName = '',
    this.skuCode = '',
    this.packageType = '',
    this.unitOfMeasure = '',
    this.quantity = '0',
    this.shelfId,
    this.shelfCode,
    this.shelfQr,
    this.rackCode,
    this.taskId,
    this.targetShelfCode,
    this.targetRackCode,
  });

  factory LpnLookup.fromJson(Map<String, dynamic> json) {
    return LpnLookup(
      id: json['lpn_container_id'] as int,
      warehouseId: json['warehouse_id'] as int,
      qr: json['qr'] as String? ?? '',
      status: parseLpnStatus(json['status'] as String?) ?? LpnStatus.planned,
      productId: json['product_id'] as int?,
      productName: json['product_name'] as String? ?? '',
      skuCode: json['sku_code'] as String? ?? '',
      packageType: json['package_type'] as String? ?? '',
      unitOfMeasure: json['unit_of_measure'] as String? ?? '',
      quantity: json['quantity']?.toString() ?? '0',
      shelfId: json['shelf_id'] as int?,
      shelfCode: json['shelf_code'] as String?,
      shelfQr: json['shelf_qr'] as String?,
      rackCode: json['rack_code'] as String?,
      taskId: json['task_id'] as int?,
      targetShelfCode: json['target_shelf_code'] as String?,
      targetRackCode: json['target_rack_code'] as String?,
    );
  }

  final int id;
  final int warehouseId;
  final String qr;
  final LpnStatus status;
  final int? productId;
  final String productName;
  final String skuCode;
  final String packageType;
  final String unitOfMeasure;
  final String quantity;
  final int? shelfId;
  final String? shelfCode;
  final String? shelfQr;
  final String? rackCode;
  final int? taskId;
  final String? targetShelfCode;
  final String? targetRackCode;
}

enum ScanLookupType { shelf, lpn }

class ScanLookupResult {
  const ScanLookupResult({required this.type, this.shelf, this.lpn});

  factory ScanLookupResult.fromJson(Map<String, dynamic> json) {
    final typeStr = json['type'] as String? ?? 'shelf';
    final type = typeStr == 'lpn' ? ScanLookupType.lpn : ScanLookupType.shelf;
    return ScanLookupResult(
      type: type,
      shelf: json['shelf'] != null
          ? ShelfLookup.fromJson(json['shelf'] as Map<String, dynamic>)
          : null,
      lpn: json['lpn'] != null
          ? LpnLookup.fromJson(json['lpn'] as Map<String, dynamic>)
          : null,
    );
  }

  final ScanLookupType type;
  final ShelfLookup? shelf;
  final LpnLookup? lpn;
}

class StockMoveResult {
  const StockMoveResult({
    required this.message,
    required this.fromShelfId,
    required this.fromShelfCode,
    required this.toShelfId,
    required this.toShelfCode,
    required this.toRackCode,
    required this.toShelfQr,
    required this.productId,
    required this.productName,
    required this.quantity,
    this.lpnContainerId,
  });

  factory StockMoveResult.fromJson(Map<String, dynamic> json) {
    return StockMoveResult(
      message: json['message'] as String? ?? '',
      fromShelfId: json['from_shelf_id'] as int,
      fromShelfCode: json['from_shelf_code'] as String? ?? '',
      toShelfId: json['to_shelf_id'] as int,
      toShelfCode: json['to_shelf_code'] as String? ?? '',
      toRackCode: json['to_rack_code'] as String? ?? '',
      toShelfQr: json['to_shelf_qr'] as String? ?? '',
      productId: json['product_id'] as int,
      productName: json['product_name'] as String? ?? '',
      quantity: json['quantity']?.toString() ?? '0',
      lpnContainerId: json['lpn_container_id'] as int?,
    );
  }

  final String message;
  final int fromShelfId;
  final String fromShelfCode;
  final int toShelfId;
  final String toShelfCode;
  final String toRackCode;
  final String toShelfQr;
  final int productId;
  final String productName;
  final String quantity;
  final int? lpnContainerId;
}

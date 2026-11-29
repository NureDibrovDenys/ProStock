/// Моделі завдань комірника (відповіді `/api/v1/tasks`).
library;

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
        TaskStatus.queued => 'У черзі',
        TaskStatus.assigned => 'Призначено',
        TaskStatus.inProgress => 'У роботі',
        TaskStatus.completed => 'Виконано',
        TaskStatus.canceled => 'Скасовано',
      };

  bool get isFinished => this == TaskStatus.completed || this == TaskStatus.canceled;
}

enum TaskStepStatus { pending, completed, canceled }

TaskStepStatus parseStepStatus(String value) => switch (value) {
      'completed' => TaskStepStatus.completed,
      'canceled' => TaskStepStatus.canceled,
      _ => TaskStepStatus.pending,
    };

/// Один крок розміщення: товар, кількість, цільова полиця.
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
    );
  }

  final int id;
  final String productName;
  final String skuCode;
  final String plannedQuantity;
  final String actualQuantity;
  final int? targetShelfId;
  final TaskStepStatus status;

  /// Порядок виконання, який порахував бекенд (ABC + відстань до входу).
  final int order;

  bool get isPending => status == TaskStepStatus.pending;
}

/// Завдання комірника з кроками.
class WarehouseTask {
  const WarehouseTask({
    required this.id,
    required this.invoiceNumber,
    required this.status,
    required this.priority,
    required this.steps,
  });

  factory WarehouseTask.fromJson(Map<String, dynamic> json) {
    final steps = (json['steps'] as List<dynamic>? ?? [])
        .map((item) => WarehouseTaskStep.fromJson(item as Map<String, dynamic>))
        .toList()
      ..sort((a, b) => a.order.compareTo(b.order));

    return WarehouseTask(
      id: json['task_id'] as int,
      invoiceNumber: json['invoice_number'] as String? ?? '',
      status: parseTaskStatus(json['task_status'] as String? ?? 'new'),
      priority: json['priority'] as int? ?? 1,
      steps: steps,
    );
  }

  final int id;
  final String invoiceNumber;
  final TaskStatus status;
  final int priority;
  final List<WarehouseTaskStep> steps;

  int get completedSteps => steps.where((step) => !step.isPending).length;

  double get progress => steps.isEmpty ? 0 : completedSteps / steps.length;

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

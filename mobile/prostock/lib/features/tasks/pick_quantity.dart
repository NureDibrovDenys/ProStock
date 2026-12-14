import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/theme.dart';
import 'task_models.dart';

/// Кількість для API: кома → крапка, без пробілів.
String normalizeQuantity(String text) => text.trim().replaceAll(',', '.');

/// Перевіряє фактично відібрану кількість: число від 0 до планової.
String? validatePickQuantity(String text, String planned) {
  final value = double.tryParse(normalizeQuantity(text));
  if (text.trim().isEmpty || value == null) return 'Вкажіть кількість';
  if (value < 0) return 'Кількість не може бути від\'ємною';
  final max = double.tryParse(planned) ?? 0;
  if (value > max) return 'Не більше ${formatQuantity(planned)} од. за кроком';
  return null;
}

/// Поле «скільки взяли» на кроці відбору з підказкою про нестачу.
class PickQuantityField extends StatelessWidget {
  const PickQuantityField({
    super.key,
    required this.controller,
    required this.plannedQuantity,
    this.onChanged,
    this.enabled = true,
  });

  final TextEditingController controller;
  final String plannedQuantity;
  final ValueChanged<String>? onChanged;
  final bool enabled;

  @override
  Widget build(BuildContext context) {
    final error = validatePickQuantity(controller.text, plannedQuantity);
    final planned = double.tryParse(plannedQuantity) ?? 0;
    final actual = double.tryParse(normalizeQuantity(controller.text));
    final shortage = error == null && actual != null && actual < planned
        ? formatQuantity((planned - actual).toString())
        : null;

    // Аркуш сканера - не Material, а TextField без нього не будується.
    return Material(
      type: MaterialType.transparency,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          TextField(
            key: const Key('pick-quantity'),
            controller: controller,
            enabled: enabled,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[0-9.,]'))],
            onChanged: onChanged,
            decoration: InputDecoration(
              labelText: 'Фактично відібрано',
              suffixText: 'з ${formatQuantity(plannedQuantity)} од.',
              errorText: error,
              border: const OutlineInputBorder(),
            ),
          ),
          if (shortage != null) ...[
            const SizedBox(height: 6),
            Row(
              children: [
                const Icon(Icons.warning_amber, size: 16, color: AppColors.warning),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    'Нестача $shortage од. — залишок лишиться на полиці за обліком',
                    style: const TextStyle(color: AppColors.warningChipText, fontSize: 12),
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

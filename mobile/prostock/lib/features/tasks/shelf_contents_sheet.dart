import 'package:flutter/material.dart';

import '../../core/api_exception.dart';
import '../../core/theme.dart';
import 'task_models.dart';
import 'tasks_repository.dart';

/// Відкриває шторку з вмістом полиці (`GET .../shelves/{shelf_id}/contents`).
Future<void> showShelfContentsSheet(
  BuildContext context, {
  required TasksApi repository,
  required int warehouseId,
  required String rackCode,
  required ShelfInfo shelf,
}) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    backgroundColor: AppColors.surface,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
    ),
    builder: (_) => ShelfContentsSheet(
      repository: repository,
      warehouseId: warehouseId,
      rackCode: rackCode,
      shelf: shelf,
    ),
  );
}

class ShelfContentsSheet extends StatefulWidget {
  const ShelfContentsSheet({
    super.key,
    required this.repository,
    required this.warehouseId,
    required this.rackCode,
    required this.shelf,
  });

  final TasksApi repository;
  final int warehouseId;
  final String rackCode;
  final ShelfInfo shelf;

  @override
  State<ShelfContentsSheet> createState() => _ShelfContentsSheetState();
}

class _ShelfContentsSheetState extends State<ShelfContentsSheet> {
  ShelfContents? _contents;
  String? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final contents = await widget.repository.shelfContents(
        widget.warehouseId,
        widget.rackCode,
        widget.shelf.id,
      );
      if (!mounted) return;
      setState(() {
        _contents = contents;
        _loading = false;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.message;
        _loading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final maxHeight = MediaQuery.sizeOf(context).height * 0.78;
    return SafeArea(
      child: ConstrainedBox(
        constraints: BoxConstraints(maxHeight: maxHeight),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 16),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          'Стелаж ${widget.rackCode} · Полиця ${widget.shelf.code}',
                          style: const TextStyle(
                            fontSize: 17,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          'Заповненість: ${widget.shelf.fillPercent.round()}%',
                          style: const TextStyle(
                            fontSize: 12,
                            color: AppColors.muted,
                          ),
                        ),
                      ],
                    ),
                  ),
                  IconButton(
                    onPressed: () => Navigator.of(context).pop(),
                    icon: const Icon(Icons.close),
                    tooltip: 'Закрити',
                  ),
                ],
              ),
              const SizedBox(height: 10),
              if (_loading)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 32),
                  child: Center(child: CircularProgressIndicator()),
                )
              else if (_error != null)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 16),
                  child: Column(
                    children: [
                      Text(
                        _error!,
                        textAlign: TextAlign.center,
                        style: const TextStyle(color: AppColors.danger),
                      ),
                      const SizedBox(height: 12),
                      OutlinedButton(
                        onPressed: _load,
                        child: const Text('Повторити'),
                      ),
                    ],
                  ),
                )
              else
                Flexible(child: _buildContents(_contents!)),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildContents(ShelfContents contents) {
    if (contents.items.isEmpty && contents.lpnContainers.isEmpty) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: 28),
        child: Center(
          child: Text(
            'На полиці зараз порожньо.',
            style: TextStyle(color: AppColors.muted, fontSize: 14),
          ),
        ),
      );
    }

    return ListView(
      shrinkWrap: true,
      children: [
        if (contents.items.isNotEmpty) ...[
          const _SectionTitle('Залишки на полиці'),
          const SizedBox(height: 6),
          for (final item in contents.items) _StockItemCard(item: item),
          const SizedBox(height: 12),
        ],
        if (contents.lpnContainers.isNotEmpty) ...[
          const _SectionTitle('LPN-контейнери'),
          const SizedBox(height: 6),
          for (final lpn in contents.lpnContainers) _LpnCard(lpn: lpn),
        ],
      ],
    );
  }
}

class _SectionTitle extends StatelessWidget {
  const _SectionTitle(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Text(
      text.toUpperCase(),
      style: const TextStyle(
        color: AppColors.muted,
        fontSize: 11,
        fontWeight: FontWeight.w700,
        letterSpacing: 0.8,
      ),
    );
  }
}

class _StockItemCard extends StatelessWidget {
  const _StockItemCard({required this.item});

  final ShelfStockItem item;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.background,
        border: Border.all(color: AppColors.border),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  item.productName,
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Text(
                '${item.quantity} ${item.packageType}'.trim(),
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w700,
                  color: AppColors.primary,
                ),
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            'SKU: ${item.skuCode}',
            style: const TextStyle(fontSize: 12, color: AppColors.muted),
          ),
          if ((item.batch != null && item.batch!.isNotEmpty) ||
              (item.lpnQr != null && item.lpnQr!.isNotEmpty)) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                if (item.batch != null && item.batch!.isNotEmpty)
                  _MetaChip(label: 'Партія: ${item.batch}'),
                if (item.lpnQr != null && item.lpnQr!.isNotEmpty)
                  _MetaChip(label: item.lpnQr!),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _LpnCard extends StatelessWidget {
  const _LpnCard({required this.lpn});

  final ShelfLpnContainer lpn;

  (String, Color, Color) get _statusStyle => switch (lpn.status) {
        LpnStatus.stored => ('На полиці', AppColors.success, AppColors.successSoft),
        LpnStatus.received => ('Прийнято', AppColors.warningChipText, AppColors.warningChip),
        LpnStatus.planned => ('Заплановано', AppColors.muted, AppColors.neutralChip),
        LpnStatus.canceled => ('Скасовано', AppColors.danger, AppColors.neutralChip),
      };

  @override
  Widget build(BuildContext context) {
    final (label, fg, bg) = _statusStyle;
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: AppColors.background,
        border: Border.all(color: AppColors.border),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Row(
        children: [
          const Icon(Icons.inventory_2_outlined, size: 18, color: AppColors.primary),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  lpn.qr,
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                if (lpn.quantity != null)
                  Text(
                    'Кількість: ${lpn.quantity}',
                    style: const TextStyle(fontSize: 12, color: AppColors.muted),
                  ),
              ],
            ),
          ),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
            decoration: BoxDecoration(
              color: bg,
              borderRadius: BorderRadius.circular(999),
            ),
            child: Text(
              label,
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w600,
                color: fg,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _MetaChip extends StatelessWidget {
  const _MetaChip({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: AppColors.neutralChip,
        borderRadius: BorderRadius.circular(6),
      ),
      child: Text(
        label,
        style: const TextStyle(fontSize: 11, color: AppColors.text),
      ),
    );
  }
}

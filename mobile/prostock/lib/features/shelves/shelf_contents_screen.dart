import 'package:flutter/material.dart';

import '../../core/api_exception.dart';
import '../../core/theme.dart';
import '../tasks/qr_scan_screen.dart';
import 'shelf_contents.dart';

/// Сканує QR полиці й відкриває її вміст. Нічого не робить, якщо сканування скасували.
Future<void> scanShelf(BuildContext context, ShelvesApi api, int? warehouseId) async {
  final messenger = ScaffoldMessenger.maybeOf(context);
  if (warehouseId == null) {
    messenger?.showSnackBar(
      const SnackBar(content: Text('Вас не призначено на склад - полиці переглядати ніде.')),
    );
    return;
  }
  final navigator = Navigator.of(context);
  final qr = await navigator.push<String>(
    MaterialPageRoute(builder: (_) => const QrScanScreen(title: 'Скануйте QR полиці')),
  );
  if (qr == null || qr.trim().isEmpty) return;
  await navigator.push(
    MaterialPageRoute<void>(
      builder: (_) => ShelfContentsScreen(api: api, warehouseId: warehouseId, qr: qr),
    ),
  );
}

/// Відкриває вміст полиці, обраної в списку стелажа (без сканування).
Future<void> openShelf(
  BuildContext context,
  ShelvesApi api, {
  required int warehouseId,
  required String rackCode,
  required int shelfId,
}) {
  return Navigator.of(context).push(
    MaterialPageRoute<void>(
      builder: (_) => ShelfContentsScreen(
        api: api,
        warehouseId: warehouseId,
        rackCode: rackCode,
        shelfId: shelfId,
      ),
    ),
  );
}

/// Вміст полиці: товари з партіями й LPN, контейнери, що ще не розміщені,
/// і заповненість за об'ємом та вагою. Полицю задає відсканований [qr]
/// або [rackCode] і [shelfId] зі списку стелажа.
class ShelfContentsScreen extends StatefulWidget {
  const ShelfContentsScreen({
    super.key,
    required this.api,
    required this.warehouseId,
    this.qr,
    this.rackCode,
    this.shelfId,
  }) : assert(qr != null || (rackCode != null && shelfId != null));

  final ShelvesApi api;
  final int warehouseId;
  final String? qr;
  final String? rackCode;
  final int? shelfId;

  @override
  State<ShelfContentsScreen> createState() => _ShelfContentsScreenState();
}

class _ShelfContentsScreenState extends State<ShelfContentsScreen> {
  // Після «Сканувати іншу полицю» екран переходить на пошук за QR
  late String? _qr = widget.qr;
  ShelfContents? _shelf;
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
      final qr = _qr;
      final shelf = qr != null
          ? await widget.api.contentsByQr(widget.warehouseId, qr)
          : await widget.api.contentsById(widget.warehouseId, widget.rackCode!, widget.shelfId!);
      if (!mounted) return;
      setState(() {
        _shelf = shelf;
        _loading = false;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _shelf = null;
        _error = e.message;
        _loading = false;
      });
    }
  }

  Future<void> _scanAnother() async {
    final qr = await Navigator.of(context).push<String>(
      MaterialPageRoute(builder: (_) => const QrScanScreen(title: 'Скануйте QR полиці')),
    );
    if (qr == null || qr.trim().isEmpty || !mounted) return;
    _qr = qr;
    await _load();
  }

  @override
  Widget build(BuildContext context) {
    final shelf = _shelf;
    return Scaffold(
      appBar: AppBar(
        title: Text(shelf == null ? 'Полиця' : 'Полиця ${shelf.location}'),
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : shelf == null
              ? _ErrorView(qr: _qr, message: _error ?? 'Не вдалося завантажити полицю', onRetry: _load)
              : RefreshIndicator(onRefresh: _load, child: _ShelfView(shelf: shelf)),
      bottomNavigationBar: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
          child: FilledButton.icon(
            onPressed: _loading ? null : _scanAnother,
            style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
            icon: const Icon(Icons.qr_code_scanner, size: 20),
            label: const Text('Сканувати іншу полицю'),
          ),
        ),
      ),
    );
  }
}

class _ShelfView extends StatelessWidget {
  const _ShelfView({required this.shelf});

  final ShelfContents shelf;

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                'Полиця ${shelf.location}',
                style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700),
              ),
            ),
            _StatusPill(active: shelf.isActive),
          ],
        ),
        const SizedBox(height: 12),
        _FillRow(
          label: "Об'єм",
          percent: shelf.volumeFillPercent,
          caption: '${_percent(shelf.volumeFillPercent)}%',
        ),
        const SizedBox(height: 6),
        _FillRow(
          label: 'Вага',
          percent: shelf.weightFillPercent,
          caption: '${_percent(shelf.weightFillPercent)}% · '
              '${_quantity(shelf.usedWeightKg)} / ${_quantity(shelf.maxWeightKg)} кг',
        ),
        if (!shelf.isActive) ...[
          const SizedBox(height: 12),
          const Text(
            'Полиця не функціонує - нові товари на неї не розміщуються.',
            style: TextStyle(color: AppColors.danger, fontSize: 13),
          ),
        ],
        const SizedBox(height: 20),
        if (shelf.isEmpty)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 24),
            child: Text(
              'На цій полиці зараз порожньо.',
              textAlign: TextAlign.center,
              style: TextStyle(color: AppColors.muted),
            ),
          ),
        if (shelf.items.isNotEmpty) ...[
          _SectionTitle('Товари · ${shelf.items.length}'),
          for (final item in shelf.items) _ItemCard(item: item),
        ],
        if (shelf.pending.isNotEmpty) ...[
          const SizedBox(height: 12),
          _SectionTitle('Очікують розміщення · ${shelf.pending.length}'),
          for (final lpn in shelf.pending)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Row(
                children: [
                  Text(lpn.qr, style: const TextStyle(fontWeight: FontWeight.w600)),
                  const Spacer(),
                  Text(
                    '${lpn.quantity == null ? '' : '${_quantity(lpn.quantity!)} · '}${lpn.statusLabel}',
                    style: const TextStyle(color: AppColors.muted, fontSize: 13),
                  ),
                ],
              ),
            ),
        ],
      ],
    );
  }
}

class _ItemCard extends StatelessWidget {
  const _ItemCard({required this.item});

  final ShelfItem item;

  @override
  Widget build(BuildContext context) {
    final batch = [item.batch, item.inboundNumber].whereType<String>().join(' · ');
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.surface,
        border: Border.all(color: AppColors.border),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(item.productName, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600)),
          const SizedBox(height: 2),
          Text(
            'SKU ${item.skuCode} · ${item.packageLabel}',
            style: const TextStyle(color: AppColors.muted, fontSize: 13),
          ),
          const SizedBox(height: 8),
          _Fact(label: 'Кількість', value: _quantity(item.quantity), strong: true),
          _Fact(label: 'Партія', value: batch.isEmpty ? '—' : batch),
          _Fact(label: 'LPN', value: item.lpnQr ?? '—'),
        ],
      ),
    );
  }
}

class _Fact extends StatelessWidget {
  const _Fact({required this.label, required this.value, this.strong = false});

  final String label;
  final String value;
  final bool strong;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 2),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 84,
            child: Text(label, style: const TextStyle(color: AppColors.muted, fontSize: 13)),
          ),
          Expanded(
            child: Text(
              value,
              style: TextStyle(fontSize: 13, fontWeight: strong ? FontWeight.w700 : FontWeight.w400),
            ),
          ),
        ],
      ),
    );
  }
}

class _FillRow extends StatelessWidget {
  const _FillRow({required this.label, required this.percent, required this.caption});

  final String label;
  final double percent;
  final String caption;

  @override
  Widget build(BuildContext context) {
    final value = (percent / 100).clamp(0.0, 1.0);
    final color = percent >= 90
        ? AppColors.danger
        : percent >= 70
            ? AppColors.warning
            : AppColors.primary;
    return Row(
      children: [
        SizedBox(
          width: 56,
          child: Text(label, style: const TextStyle(color: AppColors.muted, fontSize: 13)),
        ),
        Expanded(
          child: ClipRRect(
            borderRadius: BorderRadius.circular(999),
            child: LinearProgressIndicator(
              value: value,
              minHeight: 8,
              color: color,
              backgroundColor: AppColors.border,
            ),
          ),
        ),
        const SizedBox(width: 10),
        Text(caption, style: const TextStyle(fontSize: 12, color: AppColors.muted)),
      ],
    );
  }
}

class _StatusPill extends StatelessWidget {
  const _StatusPill({required this.active});

  final bool active;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: active ? AppColors.successSoft : AppColors.danger.withValues(alpha: 0.1),
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        active ? 'Активна' : 'Не функціонує',
        style: TextStyle(
          fontSize: 11,
          fontWeight: FontWeight.w600,
          color: active ? AppColors.success : AppColors.danger,
        ),
      ),
    );
  }
}

class _SectionTitle extends StatelessWidget {
  const _SectionTitle(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Text(text, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700)),
    );
  }
}

class _ErrorView extends StatelessWidget {
  const _ErrorView({required this.qr, required this.message, required this.onRetry});

  /// null - полицю відкрили зі списку стелажа, не скануванням.

  final String? qr;
  final String message;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.search_off, size: 48, color: AppColors.muted),
            const SizedBox(height: 12),
            Text(message, textAlign: TextAlign.center, style: const TextStyle(fontSize: 15)),
            const SizedBox(height: 6),
            if (qr != null)
              Text('Відскановано: $qr', style: const TextStyle(color: AppColors.muted, fontSize: 13)),
            const SizedBox(height: 16),
            OutlinedButton(onPressed: onRetry, child: const Text('Спробувати ще раз')),
          ],
        ),
      ),
    );
  }
}

String _percent(double value) => value.round().toString();

String _quantity(num value) {
  final text = value == value.roundToDouble() ? value.round().toString() : value.toStringAsFixed(2);
  return text.replaceAll('.', ',');
}

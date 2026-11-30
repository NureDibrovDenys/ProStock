import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import 'qr_frame.dart';

/// Повноекранне сканування QR камерою. Повертає розпізнаний код
/// через `Navigator.pop`; на платформах без камери — ручне введення.
class QrScanScreen extends StatefulWidget {
  const QrScanScreen({super.key, this.title = 'Сканування QR'});

  final String title;

  @override
  State<QrScanScreen> createState() => _QrScanScreenState();
}

class _QrScanScreenState extends State<QrScanScreen> {
  static bool get _cameraSupported =>
      !kIsWeb && (Platform.isAndroid || Platform.isIOS);

  MobileScannerController? _camera;
  bool _handled = false;

  @override
  void initState() {
    super.initState();
    if (_cameraSupported) {
      _camera = MobileScannerController(
        formats: const [BarcodeFormat.qrCode],
        facing: CameraFacing.back,
      );
    }
  }

  @override
  void dispose() {
    _camera?.dispose();
    super.dispose();
  }

  void _onDetect(BarcodeCapture capture) {
    if (_handled) return;
    for (final barcode in capture.barcodes) {
      final value = barcode.rawValue;
      if (value != null && value.isNotEmpty) {
        _handled = true;
        Navigator.of(context).pop(value);
        break;
      }
    }
  }

  Future<void> _manualEntry() async {
    final controller = TextEditingController();
    final qr = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('Ввести код вручну'),
        content: TextField(
          controller: controller,
          autofocus: true,
          decoration: const InputDecoration(
            labelText: 'QR-код',
            hintText: 'R1-1',
          ),
          onSubmitted: (value) => Navigator.of(dialogContext).pop(value),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop(),
            child: const Text('Скасувати'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(dialogContext).pop(controller.text),
            child: const Text('Перевірити'),
          ),
        ],
      ),
    );
    if (qr != null && qr.trim().isNotEmpty && mounted) {
      Navigator.of(context).pop(qr.trim());
    }
  }

  @override
  Widget build(BuildContext context) {
    const frameColor = Color(0xFFF5F5F0);
    final camera = _camera;

    return Scaffold(
      backgroundColor: const Color(0xFF262B1D),
      body: Stack(
        fit: StackFit.expand,
        children: [
          if (camera != null)
            MobileScanner(
              controller: camera,
              onDetect: _onDetect,
              errorBuilder: (context, error) => Center(
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Text(
                    'Камера недоступна: ${error.errorCode.name}',
                    textAlign: TextAlign.center,
                    style: const TextStyle(color: frameColor),
                  ),
                ),
              ),
            )
          else
            const Center(
              child: Padding(
                padding: EdgeInsets.all(24),
                child: Text(
                  'Камера недоступна на цій платформі. Введіть код вручну.',
                  textAlign: TextAlign.center,
                  style: TextStyle(color: frameColor),
                ),
              ),
            ),
          SafeArea(
            child: Column(
              children: [
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                  child: Row(
                    children: [
                      Material(
                        color: Colors.black.withValues(alpha: 0.35),
                        shape: const CircleBorder(),
                        child: InkWell(
                          onTap: () => Navigator.of(context).pop(),
                          customBorder: const CircleBorder(),
                          child: const Padding(
                            padding: EdgeInsets.all(8),
                            child: Icon(Icons.close, color: frameColor, size: 20),
                          ),
                        ),
                      ),
                      Expanded(
                        child: Center(
                          child: Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 14,
                              vertical: 7,
                            ),
                            decoration: BoxDecoration(
                              color: Colors.black.withValues(alpha: 0.35),
                              borderRadius: BorderRadius.circular(999),
                            ),
                            child: Text(
                              widget.title,
                              style: const TextStyle(
                                color: frameColor,
                                fontSize: 12,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(width: 36),
                    ],
                  ),
                ),
                Expanded(
                  child: Center(
                    child: SizedBox(
                      width: 240,
                      height: 240,
                      child: CustomPaint(
                        painter: QrFramePainter(color: frameColor),
                        child: Center(
                          child: Container(
                            width: 180,
                            height: 2,
                            color: frameColor.withValues(alpha: 0.8),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
                const Text(
                  'Наведіть камеру на QR-код',
                  style: TextStyle(color: frameColor, fontSize: 13),
                ),
                const SizedBox(height: 16),
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
                  child: OutlinedButton.icon(
                    onPressed: _manualEntry,
                    style: OutlinedButton.styleFrom(
                      foregroundColor: frameColor,
                      side: const BorderSide(color: frameColor),
                      minimumSize: const Size.fromHeight(48),
                    ),
                    icon: const Icon(Icons.keyboard, size: 18),
                    label: const Text('Ввести код вручну'),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

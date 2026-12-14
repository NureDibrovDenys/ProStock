import 'package:cookie_jar/cookie_jar.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:prostock/core/api_client.dart';
import 'package:prostock/core/api_exception.dart';
import 'package:prostock/features/auth/auth_controller.dart';
import 'package:prostock/features/auth/auth_repository.dart';
import 'package:prostock/features/auth/auth_user.dart';
import 'package:prostock/features/profile/profile_screen.dart';

const _user = AuthUser(
  id: 5,
  email: 'worker@prostock.com',
  firstName: 'Іван',
  lastName: 'Комірник',
  role: 'storekeeper',
  status: 'active',
  warehouseId: 1,
  permissions: {},
);

/// Репозиторій без мережі: вхід одразу успішний, зміну пароля задає тест.
class _FakeAuthRepository extends AuthRepository {
  _FakeAuthRepository() : super(ApiClient(cookieJar: CookieJar()));

  Future<AuthUser> Function(String current, String next)? onChange;
  final changes = <(String, String)>[];

  @override
  Future<AuthUser> login(String email, String password) async => _user;

  @override
  Future<AuthUser> changePassword({required String currentPassword, required String newPassword}) {
    changes.add((currentPassword, newPassword));
    return onChange?.call(currentPassword, newPassword) ?? Future.value(_user);
  }
}

void main() {
  late _FakeAuthRepository repository;
  late AuthController auth;

  setUp(() async {
    repository = _FakeAuthRepository();
    auth = AuthController(repository);
    await auth.login(_user.email, 'Old12345');
  });

  Future<void> openForm(WidgetTester tester) async {
    tester.view.physicalSize = const Size(800, 1600);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: ProfileScreen(auth: auth))));
    await tester.tap(find.text('Змінити пароль'));
    await tester.pumpAndSettle();
  }

  Future<void> fill(WidgetTester tester, String current, String next, String confirm) async {
    await tester.enterText(find.widgetWithText(TextFormField, 'Поточний пароль'), current);
    await tester.enterText(find.widgetWithText(TextFormField, 'Новий пароль'), next);
    await tester.enterText(find.widgetWithText(TextFormField, 'Підтвердіть новий пароль'), confirm);
    await tester.tap(find.text('Зберегти пароль'));
    await tester.pumpAndSettle();
  }

  testWidgets('порожня форма не відправляється', (tester) async {
    await openForm(tester);

    await tester.tap(find.text('Зберегти пароль'));
    await tester.pumpAndSettle();

    expect(find.text('Введіть поточний пароль'), findsOneWidget);
    expect(find.text('Введіть новий пароль'), findsOneWidget);
    expect(repository.changes, isEmpty);
  });

  testWidgets('новий пароль перевіряється за правилами бекенду', (tester) async {
    await openForm(tester);

    await fill(tester, 'Old12345', 'short1A', 'short1A');
    expect(find.text('Мінімум 8 символів'), findsOneWidget);

    await fill(tester, 'Old12345', 'newpassword1', 'newpassword1');
    expect(find.text('Додайте хоча б одну велику літеру'), findsOneWidget);

    await fill(tester, 'Old12345', 'Newpassword', 'Newpassword');
    expect(find.text('Додайте хоча б одну цифру'), findsOneWidget);

    await fill(tester, 'Old12345', 'Old12345', 'Old12345');
    expect(find.text('Новий пароль має відрізнятися від поточного'), findsOneWidget);

    await fill(tester, 'Old12345', 'New12345', 'New12346');
    expect(find.text('Паролі не збігаються'), findsOneWidget);

    expect(repository.changes, isEmpty);
  });

  testWidgets('помилка сервера показується у формі', (tester) async {
    repository.onChange = (_, _) async => throw const ApiException('Неправильний поточний пароль', statusCode: 400);
    await openForm(tester);

    await fill(tester, 'Wrong123', 'New12345', 'New12345');

    expect(find.text('Неправильний поточний пароль'), findsOneWidget);
    expect(find.text('Зберегти пароль'), findsOneWidget);
  });

  testWidgets('успішна зміна закриває форму й показує повідомлення', (tester) async {
    await openForm(tester);

    await fill(tester, 'Old12345', 'New12345', 'New12345');

    expect(repository.changes, [('Old12345', 'New12345')]);
    expect(find.text('Зберегти пароль'), findsNothing);
    expect(find.text('Пароль успішно змінено'), findsOneWidget);
    expect(auth.user?.email, _user.email);
  });
}

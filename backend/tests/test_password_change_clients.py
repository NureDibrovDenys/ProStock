"""Зміна пароля у веб-інтерфейсі та мобільному додатку: контракт з API і правила складності.

Браузера й Flutter у бекенд-тестах немає, тож перевіряємо те, що можна довести з коду:
- форма викликає правильний ендпоінт із правильними полями (звірка зі схемою Pydantic);
- клієнтська валідація пароля збігається з серверною (веб - виконується справжній
  validation.ts через Node; мобільний - правила витягуються з Dart-коду та
  відтворюються в Python);
- у формах є всі елементи: три поля, підтвердження, показ паролів, помилки, успіх;
- повідомлення, за якими клієнт розпізнає відповіді сервера, збігаються з бекендом.

Каталоги frontend/ і mobile/ мають бути поруч із backend/ (у Docker їх треба
змонтувати: -v ./frontend:/frontend -v ./mobile:/mobile). Інакше тести пропускаються.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.core.password_policy import validate_password_strength
from app.users.schemas import ChangePasswordPayload

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "frontend" / "src"
MOBILE = ROOT / "mobile" / "prostock"
BACKEND_AUTH = Path(__file__).resolve().parents[1] / "app" / "routers" / "auth.py"

needs_web = pytest.mark.skipif(not WEB.exists(), reason="каталог frontend відсутній")
needs_mobile = pytest.mark.skipif(not MOBILE.exists(), reason="каталог mobile відсутній")


def read(base: Path, relative: str) -> str:
    return (base / relative).read_text(encoding="utf-8")


# Паролі для порівняння правил. Емодзі (поза BMP) - це 2 одиниці UTF-16, але 1 символ
# для бекенду: клієнти мають рахувати символи, а не одиниці UTF-16.
POLICY_MATRIX = [
    "😀😀😀😀Aa1", "😀😀😀😀😀Aa1", "Aa1" + "😀" * 40, "Aa1" + "😀" * 17,
    "", "a", "Aa1", "Abcde1x", "Abcdef1x", "abcdefg1", "ABCDEFG1", "Abcdefgh", "12345678",
    " " * 12, "Pass word 1!", "Aa1" + "x" * 69, "Aa1" + "x" * 70, "Aa1" + "x" * 130,
    "Пароль123", "парольбез1", "ПАРОЛЬБЕЗ1", "Парольбезцифри", "Їжак1234", "їжак1234", "ЇЖАК1234",
    "Ґанок123", "Аб1" + "в" * 33, "Аб1" + "в" * 34, "Aa1" + "я" * 40, "Різне Mix 9",
    "ÀÉÎõü1Ab", "Passw0rd", "password", "PASSWORD1", "Pass1\t", "A1" + "b" * 6,
]


def backend_accepts(password: str) -> bool:
    try:
        validate_password_strength(password)
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# Веб: контракт
# ---------------------------------------------------------------------------

@needs_web
def test_web_api_call_matches_backend_schema():
    source = read(WEB, "api/auth.ts")
    body = re.search(r"export async function changePassword.*?body:\s*\{(.*?)\}", source, re.S)
    assert body, "функція changePassword не знайдена"

    assert "'/auth/change-password'" in source and "method: 'POST'" in source
    assert set(re.findall(r"(\w+):", body.group(1))) == set(ChangePasswordPayload.model_fields)


@needs_web
def test_web_stores_new_access_token_after_change():
    source = read(WEB, "api/auth.ts")
    block = source[source.index("export async function changePassword"):]

    assert "setAccessToken(data.access_token)" in block, "поточна сесія має отримати новий токен"
    assert "user: data.user" in block


@needs_web
def test_web_auth_context_applies_returned_session():
    source = read(WEB, "auth/AuthContext.tsx")

    assert "changePassword: (" in source
    assert re.search(r"await changePasswordRequest\([^)]*\);\s*applySession\(next\)", source, re.S)


@needs_web
def test_web_profile_route_is_protected_and_linked_from_navbar():
    app = read(WEB, "App.tsx")
    navbar = read(WEB, "components/NavBar.tsx")
    guard = app.index("<Route element={<RequireAuth />}>")

    assert app.index('path="/profile"') > guard, "/profile має бути всередині RequireAuth"
    assert "<ProfilePage />" in app
    assert navbar.count('to="/profile"') >= 1


# ---------------------------------------------------------------------------
# Веб: форма
# ---------------------------------------------------------------------------

@needs_web
def test_web_form_has_three_password_fields_with_correct_autocomplete():
    page = read(WEB, "pages/ProfilePage.tsx")

    for label in ("Поточний пароль", "Новий пароль", "Підтвердження нового пароля"):
        assert f'label="{label}"' in page
    assert page.count('autoComplete="current-password"') == 1
    assert page.count('autoComplete="new-password"') == 2
    assert page.count("type={showPasswords ? 'text' : 'password'}") == 3, "поля за замовчуванням приховані"
    assert "const [showPasswords, setShowPasswords] = useState(false)" in page


@needs_web
def test_web_form_validates_before_sending():
    page = read(WEB, "pages/ProfilePage.tsx")

    assert "validateNewPassword(form.newPassword)" in page
    for message in (
        "Введіть поточний пароль",
        "Новий пароль повинен відрізнятися від поточного",
        "Підтвердіть новий пароль",
        "Паролі не збігаються",
    ):
        assert message in page, message
    # запит іде лише коли помилок немає
    assert "if (Object.values(nextErrors).some(Boolean)) return;" in page
    assert page.index("if (Object.values(nextErrors).some(Boolean)) return;") < page.index("await changePassword(")
    assert "<form" in page and "noValidate" in page


@needs_web
def test_web_form_prevents_double_submit_and_resets_after_success():
    page = read(WEB, "pages/ProfilePage.tsx")

    assert "if (isPending) return;" in page
    assert page.count("disabled={isPending}") >= 4          # три поля та кнопка
    assert "setForm(emptyForm)" in page and "setShowPasswords(false)" in page
    assert "Інші сесії завершено" in page


@needs_web
def test_web_form_maps_server_errors_to_fields():
    page = read(WEB, "pages/ProfilePage.tsx")
    backend = BACKEND_AUTH.read_text(encoding="utf-8")
    wrong_password = re.search(r'error\.message === \'([^\']+)\'', page).group(1)

    assert f'detail="{wrong_password}"' in backend or f'detail="{wrong_password}",' in backend, (
        "текст, за яким веб розпізнає неправильний поточний пароль, має збігатися з бекендом"
    )
    assert "error.status === 400" in page and "currentPassword: error.message" in page
    assert "error.status === 422" in page and "newPassword: error.message" in page
    assert "role=\"alert\"" in page, "решту помилок видно скрінрідерам"


@needs_web
def test_web_form_explains_policy_and_session_termination():
    page = read(WEB, "pages/ProfilePage.tsx")

    assert "Мінімум 8 символів, велика та мала літера, цифра." in page
    assert "інші активні сесії будуть" in page


# ---------------------------------------------------------------------------
# Веб: збіг правил із бекендом (виконується справжній validation.ts)
# ---------------------------------------------------------------------------

def _node_supports_ts() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip().lstrip("v")
    major, minor = (int(part) for part in version.split(".")[:2])
    return (major, minor) >= (22, 6)


@needs_web
@pytest.mark.skipif(not _node_supports_ts(), reason="потрібен Node.js >= 22.6 (запуск .ts без збирання)")
def test_web_password_rules_match_backend():
    script = (
        f"import {{ validateNewPassword }} from {json.dumps((WEB / 'lib' / 'validation.ts').as_uri())};"
        "const input = JSON.parse(process.env.PASSWORDS);"
        "console.log(JSON.stringify(input.map((v) => validateNewPassword(v) === undefined)));"
    )
    result = subprocess.run(
        [shutil.which("node"), "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e", script],
        env={**os.environ, "PASSWORDS": json.dumps(POLICY_MATRIX)},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr

    web = dict(zip(POLICY_MATRIX, json.loads(result.stdout)))
    mismatches = {p: (web[p], backend_accepts(p)) for p in POLICY_MATRIX if web[p] != backend_accepts(p)}
    assert mismatches == {}, f"(веб, бекенд): {mismatches}"


@needs_web
def test_web_password_limits_are_the_same_numbers_as_backend():
    from app.core.password_policy import MAX_PASSWORD_BYTES, MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH

    source = read(WEB, "lib/validation.ts")

    assert f"MIN_PASSWORD_LENGTH = {MIN_PASSWORD_LENGTH}" in source
    assert f"MAX_PASSWORD_LENGTH = {MAX_PASSWORD_LENGTH}" in source
    assert f"MAX_PASSWORD_BYTES = {MAX_PASSWORD_BYTES}" in source


# ---------------------------------------------------------------------------
# Мобільний додаток: контракт
# ---------------------------------------------------------------------------

@needs_mobile
def test_mobile_repository_calls_change_password_endpoint_with_schema_fields():
    source = read(MOBILE, "lib/features/auth/auth_repository.dart")
    method = source[source.index("Future<AuthUser> changePassword"):]
    method = method[:method.index("AuthUser _applySession")]

    assert "'/auth/change-password'" in method and ".post<" in method
    assert set(re.findall(r"'(\w+)':", method)) == set(ChangePasswordPayload.model_fields)
    assert "_applySession(response.data!)" in method, "новий access-токен зберігається"
    assert "ApiException.fromDio(e)" in method


@needs_mobile
def test_mobile_controller_updates_user_after_change():
    source = read(MOBILE, "lib/features/auth/auth_controller.dart")
    method = source[source.index("Future<void> changePassword"):]
    method = method[:method.index("Future<void> logout")]

    assert "_repository.changePassword(" in method
    assert "_setUser(user)" in method


@needs_mobile
def test_mobile_error_messages_come_from_server_detail():
    source = read(MOBILE, "lib/core/api_exception.dart")

    assert "data['detail'] is String" in source
    assert "ApiException(data['detail'] as String" in source


# ---------------------------------------------------------------------------
# Мобільний додаток: форма
# ---------------------------------------------------------------------------

@needs_mobile
def test_mobile_profile_has_change_password_button_and_sheet():
    screen = read(MOBILE, "lib/features/profile/profile_screen.dart")

    assert "label: const Text('Змінити пароль')" in screen
    assert "onPressed: () => _openChangePassword(context)" in screen
    assert "showModalBottomSheet<bool>" in screen and "isScrollControlled: true" in screen
    assert "_ChangePasswordSheet(auth: auth)" in screen


@needs_mobile
def test_mobile_form_fields_and_obscuring():
    screen = read(MOBILE, "lib/features/profile/profile_screen.dart")

    for label in ("Поточний пароль", "Новий пароль", "Підтвердіть новий пароль"):
        assert f"labelText: '{label}'" in screen
    assert "bool _obscure = true;" in screen
    assert screen.count("obscureText: _obscure") == 3
    assert "tooltip: _obscure ? 'Показати паролі' : 'Сховати паролі'" in screen
    for controller in ("_currentCtrl", "_newCtrl", "_confirmCtrl"):
        assert f"{controller}.dispose();" in screen, f"{controller} не звільняється"


@needs_mobile
def test_mobile_form_validation_messages():
    screen = read(MOBILE, "lib/features/profile/profile_screen.dart")

    for message in (
        "Введіть поточний пароль",
        "Введіть новий пароль",
        "Додайте хоча б одну велику літеру",
        "Додайте хоча б одну малу літеру",
        "Додайте хоча б одну цифру",
        "Новий пароль має відрізнятися від поточного",
        "Паролі не збігаються",
    ):
        assert message in screen, message
    assert "if (!(_formKey.currentState?.validate() ?? false)) return;" in screen


@needs_mobile
def test_mobile_form_submit_flow():
    screen = read(MOBILE, "lib/features/profile/profile_screen.dart")

    assert "widget.auth.changePassword(_currentCtrl.text, _newCtrl.text)" in screen
    assert "Navigator.of(context).pop(true)" in screen
    assert "onPressed: _busy ? null : _submit" in screen, "кнопка заблокована під час запиту"
    assert "onFieldSubmitted: (_) => _busy ? null : _submit()" in screen
    assert "on ApiException catch (e)" in screen and "_error = e.message" in screen
    assert "Пароль успішно змінено" in screen
    assert "if (!mounted) return;" in screen, "немає використання контексту після dispose"


@needs_mobile
def test_mobile_flutter_widget_test_exists_for_the_form():
    test_file = MOBILE / "test" / "change_password_test.dart"

    assert test_file.exists()
    assert "ProfileScreen" in test_file.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Мобільний додаток: збіг правил із бекендом
# ---------------------------------------------------------------------------

def _dart_policy():
    """Правила з _validateNewPassword у Dart-коді, відтворені в Python."""
    screen = read(MOBILE, "lib/features/profile/profile_screen.dart")
    body = screen[screen.index("String? _validateNewPassword"):]
    body = body[:body.index("Future<void> _submit")]

    regexes = dict(re.findall(r"static final (_\w+Re) = RegExp\(r'([^']+)'\)", screen))
    min_match = re.search(r"v\.(runes\.)?length < (\d+)", body)
    max_match = re.search(r"v\.(runes\.)?length > (\d+)", body)
    code_points = bool(min_match.group(1)) and bool(max_match.group(1))
    limits = {
        "min": int(min_match.group(2)),
        "max": int(max_match.group(2)),
        "bytes": int(re.search(r"utf8\.encode\(v\)\.length > (\d+)", body).group(1)),
    }
    compiled = {name: re.compile(pattern.replace(r"\d", "[0-9]")) for name, pattern in regexes.items()}

    def validate(value: str) -> bool:
        # v.length у Dart - одиниці UTF-16, v.runes.length - символи (як len() у Python)
        length = len(value) if code_points else len(value.encode("utf-16-le")) // 2
        return not (
            length == 0
            or length < limits["min"]
            or length > limits["max"]
            or len(value.encode("utf-8")) > limits["bytes"]
            or not compiled["_upperRe"].search(value)
            or not compiled["_lowerRe"].search(value)
            or not compiled["_digitRe"].search(value)
        )

    return validate, limits, regexes


@needs_mobile
def test_mobile_password_limits_are_the_same_numbers_as_backend():
    from app.core.password_policy import MAX_PASSWORD_BYTES, MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH

    _, limits, regexes = _dart_policy()

    assert limits == {"min": MIN_PASSWORD_LENGTH, "max": MAX_PASSWORD_LENGTH, "bytes": MAX_PASSWORD_BYTES}
    assert set(regexes) == {"_upperRe", "_lowerRe", "_digitRe"}



@needs_mobile
@needs_web
def test_web_and_mobile_use_the_same_character_classes():
    web = read(WEB, "lib/validation.ts")
    _, _, regexes = _dart_policy()

    for name in ("_upperRe", "_lowerRe", "_digitRe"):
        assert regexes[name] in web, f"{name}: {regexes[name]} відсутній у validation.ts"


import { useState, type FormEvent } from 'react';
import { UserRound } from 'lucide-react';
import { toast } from 'react-toastify';
import { ApiError } from '../api/client';
import { ROLE_LABELS } from '../api/users';
import { useAuth } from '../auth/AuthContext';
import { Button } from '../components/Button';
import { Input } from '../components/Input';
import { validateNewPassword } from '../lib/validation';
import styles from './ProfilePage.module.css';

type FormState = {
  currentPassword: string;
  newPassword: string;
  confirmPassword: string;
};

type Errors = Partial<Record<keyof FormState, string>>;

const emptyForm: FormState = {
  currentPassword: '',
  newPassword: '',
  confirmPassword: '',
};

export function ProfilePage() {
  const { session, changePassword } = useAuth();

  const [form, setForm] = useState<FormState>(emptyForm);
  const [errors, setErrors] = useState<Errors>({});
  const [serverError, setServerError] = useState('');
  const [isPending, setIsPending] = useState(false);
  const [showPasswords, setShowPasswords] = useState(false);

  const user = session?.user;

  const update = (field: keyof FormState, value: string) => {
    setForm((prev) => ({ ...prev, [field]: value }));
    setErrors((prev) => ({ ...prev, [field]: undefined }));
    setServerError('');
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    if (isPending) return;

    const nextErrors: Errors = {};

    if (!form.currentPassword) {
      nextErrors.currentPassword = 'Введіть поточний пароль';
    }

    const passwordError = validateNewPassword(form.newPassword);

    if (passwordError) {
      nextErrors.newPassword = passwordError;
    } else if (form.currentPassword === form.newPassword) {
      nextErrors.newPassword =
        'Новий пароль повинен відрізнятися від поточного';
    }

    if (!form.confirmPassword) {
      nextErrors.confirmPassword = 'Підтвердіть новий пароль';
    } else if (form.newPassword !== form.confirmPassword) {
      nextErrors.confirmPassword = 'Паролі не збігаються';
    }

    setErrors(nextErrors);
    setServerError('');

    if (Object.values(nextErrors).some(Boolean)) return;

    setIsPending(true);

    try {
      await changePassword(
        form.currentPassword,
        form.newPassword,
      );

      setForm(emptyForm);
      setShowPasswords(false);

      toast.success(
        'Пароль успішно змінено. Інші сесії завершено.',
      );
    } catch (error) {
    if (
        error instanceof ApiError &&
        error.status === 400 &&
        error.message === 'Неправильний поточний пароль'
    ) {
        setErrors((prev) => ({
        ...prev,
        currentPassword: error.message,
        }));
    } else if (error instanceof ApiError && error.status === 422) {
        setErrors((prev) => ({
        ...prev,
        newPassword: error.message,
        }));
    } else {
        setServerError(
        error instanceof ApiError
            ? error.message
            : 'Не вдалося змінити пароль',
        );
    }
    } finally {
    setIsPending(false);
    }
  };

  if (!user) return null;

  return (
    <div className={styles.page}>
      <div className={styles.card}>
        <h1 className={styles.title}>Мій профіль</h1>

        <div className={styles.profile}>
          <div className={styles.avatar}>
            <UserRound size={32} aria-hidden />
          </div>

          <div className={styles.userInfo}>
            <h2>
              {user.first_name} {user.last_name}
            </h2>

            <p>{user.user_email}</p>

            <p className={styles.role}>
              {ROLE_LABELS[user.role] ?? user.role}
            </p>
          </div>
        </div>

        <div className={styles.divider} />

        <form
          className={styles.form}
          onSubmit={handleSubmit}
          noValidate
        >
          <h2 className={styles.subtitle}>Зміна пароля</h2>

          <Input
            label="Поточний пароль"
            type={showPasswords ? 'text' : 'password'}
            autoComplete="current-password"
            value={form.currentPassword}
            onChange={(event) =>
              update('currentPassword', event.target.value)
            }
            error={errors.currentPassword}
            disabled={isPending}
            required
          />

          <Input
            label="Новий пароль"
            type={showPasswords ? 'text' : 'password'}
            autoComplete="new-password"
            value={form.newPassword}
            onChange={(event) =>
              update('newPassword', event.target.value)
            }
            error={errors.newPassword}
            hint="Мінімум 8 символів, велика та мала літера, цифра."
            disabled={isPending}
            required
          />

          <Input
            label="Підтвердження нового пароля"
            type={showPasswords ? 'text' : 'password'}
            autoComplete="new-password"
            value={form.confirmPassword}
            onChange={(event) =>
              update('confirmPassword', event.target.value)
            }
            error={errors.confirmPassword}
            disabled={isPending}
            required
          />

          <label className={styles.showPasswords}>
            <input
              type="checkbox"
              checked={showPasswords}
              onChange={(event) =>
                setShowPasswords(event.target.checked)
              }
            />
            Показати паролі
          </label>

          <p className={styles.hint}>
            Після зміни пароля інші активні сесії будуть
            завершені.
          </p>

          {serverError && (
            <p className={styles.error} role="alert">
              {serverError}
            </p>
          )}

          <Button
            type="submit"
            variant="save"
            disabled={isPending}
            block
          >
            {isPending ? 'Збереження...' : 'Змінити пароль'}
          </Button>
        </form>
      </div>
    </div>
  );
}

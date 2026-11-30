import { create } from 'zustand';
import { api, type ApiError } from '@/service/api/apiClient';

const DEFAULT_WAIT_MESSAGE = 'Too many wrong passphrases. Wait a few minutes and try again.';

function waitMessage(body: string): string {
  try {
    const detail = JSON.parse(body)?.detail;
    return typeof detail === 'string' && detail ? detail : DEFAULT_WAIT_MESSAGE;
  } catch {
    return DEFAULT_WAIT_MESSAGE;
  }
}

interface AuthState {
  authenticated: boolean;
  /** True once the first session check has answered, either way. */
  sessionChecked: boolean;
  loading: boolean;
  error: string | null;
  checkSession: () => Promise<void>;
  login: (password: string) => Promise<void>;
  logout: () => Promise<void>;
}

const useAuthenticationStore = create<AuthState>((set) => ({
  authenticated: false,
  sessionChecked: false,
  loading: false,
  error: null,

  checkSession: async () => {
    try {
      await api.get('/auth/me');
      set({ authenticated: true, sessionChecked: true });
    } catch {
      set({ authenticated: false, sessionChecked: true });
    }
  },

  login: async (password: string) => {
    set({ loading: true, error: null });
    try {
      await api.post('/auth/login', { password });
      set({ authenticated: true });
    } catch (err: any) {
      const message = String(err?.message || 'Sign in failed');
      if ((err as ApiError | undefined)?.status === 429) {
        // The backend says how long to wait after too many wrong passphrases.
        set({ error: waitMessage(String((err as ApiError).body ?? '')) });
      } else if (message.includes('API error 401')) {
        set({ error: 'Incorrect passphrase. Please try again.' });
      } else if (message.toLowerCase().includes('timed out')) {
        set({ error: 'Login timed out. Backend may be starting up; try again in a few seconds.' });
      } else if (message.toLowerCase().includes('could not reach backend')) {
        set({ error: 'Backend is unreachable. Check Docker containers and network, then retry.' });
      } else {
        set({ error: message });
      }
      throw err;
    } finally {
      set({ loading: false });
    }
  },

  logout: async () => {
    set({ loading: true });
    try {
      await api.post('/auth/logout', {});
    } finally {
      set({ authenticated: false, loading: false });
    }
  },
}));

export default useAuthenticationStore;
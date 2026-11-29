import AsyncStorage from '@react-native-async-storage/async-storage';

export type Connection = { baseUrl: string; token: string };

const CONNECTION_KEY = 'connection';

export const defaultConnection: Connection = {
  baseUrl: process.env.EXPO_PUBLIC_BACKEND_URL ?? 'http://192.168.1.10:8000',
  token: process.env.EXPO_PUBLIC_API_TOKEN ?? 'dev-token',
};

let current: Connection = defaultConnection;

export function getConnection(): Connection {
  return current;
}

export async function loadConnection(): Promise<Connection> {
  try {
    const raw = await AsyncStorage.getItem(CONNECTION_KEY);
    if (raw) current = { ...defaultConnection, ...JSON.parse(raw) };
  } catch {
    // keep defaults
  }
  return current;
}

export async function saveConnection(conn: Connection): Promise<void> {
  current = { baseUrl: conn.baseUrl.replace(/\/+$/, ''), token: conn.token.trim() };
  await AsyncStorage.setItem(CONNECTION_KEY, JSON.stringify(current));
}

/** Offline cache: last vehicle status and last plans, shown when the backend is unreachable. */
export async function cacheSet(key: string, value: unknown): Promise<void> {
  try {
    await AsyncStorage.setItem(`cache:${key}`, JSON.stringify({ savedAt: new Date().toISOString(), value }));
  } catch {
    // cache is best effort
  }
}

export async function cacheGet<T>(key: string): Promise<{ savedAt: string; value: T } | null> {
  try {
    const raw = await AsyncStorage.getItem(`cache:${key}`);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

import { useColorScheme } from 'react-native';

const light = {
  bg: '#F5F6F8',
  card: '#FFFFFF',
  text: '#0B0F14',
  muted: '#5B6573',
  border: '#E1E4EA',
  accent: '#1F6FEB',
  accentText: '#FFFFFF',
  free: '#1A9E55',
  busy: '#D98E04',
  bad: '#D1372E',
  unknown: '#8A939F',
  warnBg: '#FFF4D6',
  errorBg: '#FDE4E2',
  added: '#E3F6EA',
  removed: '#FDE4E2',
};

const dark: typeof light = {
  bg: '#0B0F14',
  card: '#151B23',
  text: '#F1F3F5',
  muted: '#9AA4B1',
  border: '#28313C',
  accent: '#4C8DFF',
  accentText: '#FFFFFF',
  free: '#3CCB7F',
  busy: '#F2B33D',
  bad: '#FF6B61',
  unknown: '#6E7782',
  warnBg: '#3A2E0F',
  errorBg: '#3D1714',
  added: '#123322',
  removed: '#3D1714',
};

export type Theme = typeof light;

export function useTheme(): Theme & { dark: boolean } {
  const scheme = useColorScheme();
  return scheme === 'dark' ? { ...dark, dark: true } : { ...light, dark: false };
}

// Google map style for night driving (keeps the Google map, only recolours it)
export const darkMapStyle = [
  { elementType: 'geometry', stylers: [{ color: '#1d2430' }] },
  { elementType: 'labels.text.fill', stylers: [{ color: '#8a93a0' }] },
  { elementType: 'labels.text.stroke', stylers: [{ color: '#1d2430' }] },
  { featureType: 'road', elementType: 'geometry', stylers: [{ color: '#2c3644' }] },
  { featureType: 'road.highway', elementType: 'geometry', stylers: [{ color: '#3b4757' }] },
  { featureType: 'water', elementType: 'geometry', stylers: [{ color: '#0e1621' }] },
  { featureType: 'poi', stylers: [{ visibility: 'off' }] },
];

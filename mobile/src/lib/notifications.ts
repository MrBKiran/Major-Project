/**
 * expo-notifications, or null inside Expo Go.
 *
 * Expo Go lacks some of the library's native modules, and merely loading it there
 * throws before the first screen can open. A development or release build has them.
 */

import { IN_EXPO_GO } from '@/lib/expo-go';

export const Notifications: typeof import('expo-notifications') | null = IN_EXPO_GO
  ? null
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  : require('expo-notifications');

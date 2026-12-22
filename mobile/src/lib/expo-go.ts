/**
 * Whether the app is running inside Expo Go, which lacks Google's sign-in module
 * and some notification modules. A development or release build has them.
 * Tests stand in for a real build (jest.setup.ts).
 */

import { isRunningInExpoGo } from 'expo';

export const IN_EXPO_GO = isRunningInExpoGo();

import AsyncStorage from "@react-native-async-storage/async-storage";
import { createSessionStorage } from "../helpers/SessionStorage";

// Tokens are isolated from the display profile under a dedicated key (`AUTH_TOKEN_KEY`).
// When `expo-secure-store` is installed and the native dev client is rebuilt, swap
// `tokenStorage` here to an `expo-secure-store` adapter without changing any caller.
const sessionStorage = createSessionStorage({
  profileStorage: AsyncStorage,
  tokenStorage: AsyncStorage,
});

export const saveUserSession = sessionStorage.saveSession;
export const loadUserSession = sessionStorage.loadSession;
export const clearUserSession = sessionStorage.clearSession;

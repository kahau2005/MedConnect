import "react-native-gesture-handler";
import { useEffect, useReducer, useRef } from "react";
import { createNativeStackNavigator } from "@react-navigation/native-stack";
import {
  createNavigationContainerRef,
  NavigationContainer,
} from "@react-navigation/native";
import { Alert, Platform, StyleSheet } from "react-native";
import { GestureHandlerRootView } from "react-native-gesture-handler";
import { SafeAreaProvider } from "react-native-safe-area-context";
import { mergeThemes, OverlayProvider } from "stream-chat-expo";
import {
  getMessaging,
  onMessage,
  onTokenRefresh,
} from "@react-native-firebase/messaging";
import Home from "./screens/Home/Home";
import Appointment from "./screens/Appointment/Appointment";
import {
  configureFonts,
  MD3LightTheme,
  PaperProvider,
} from "react-native-paper";
import Specialty from "./screens/Specialty/Specialty";
import Doctor from "./screens/Doctor/Doctor";
import Service from "./screens/Service/Service";
import Payment from "./screens/Payment/Payment";
import ChatStream from "./screens/ChatStream/ChatStream";
import Login from "./screens/Login/Login";
import { UserContext } from "./contexts/UserContext";
import UserReducer from "./reducers/UserReducer";
import CallStream from "./screens/CallStream/CallStream";
import Register from "./screens/Register/Register";
import { registerDevice } from "./configs/FCMService";
import { setUnauthorizedHandler } from "./configs/Apis";
import { createUnauthorizedSessionHandler } from "./helpers/AuthSession";
import { clearUserSession, loadUserSession } from "./configs/SessionStore";

const Stack = createNativeStackNavigator();

const fontConfig = {
  customVariant: {
    fontFamily: Platform.select({
      android: "Roboto",
      web: "Roboto",
      ios: "System",
      default: "Roboto",
    }),
    fontWeight: "400",
    letterSpacing: 0.5,
    lineHeight: 22,
    fontSize: 20,
  },
};

const LIGHT_CHAT_THEME = mergeThemes({ scheme: "light" });

const theme = {
  ...MD3LightTheme,
  fonts: configureFonts({ config: fontConfig }),
};

export default function App() {
  const [user, dispatch] = useReducer(UserReducer, null);
  const userRef = useRef(user);
  userRef.current = user;
  const navigationRef = useRef(createNavigationContainerRef()).current;

  const checkPersistedUser = async () => {
    try {
      const persistedUser = await loadUserSession();
      if (persistedUser) {
        dispatch({
          type: "LOGIN",
          payload: persistedUser,
        });
      }
    } catch (err) {}
  };
  useEffect(() => {
    checkPersistedUser();
  }, []);

  useEffect(() => {
    const handleUnauthorized = createUnauthorizedSessionHandler({
      getCurrentUser: () => userRef.current,
      clearStoredUser: () => clearUserSession(),
      onLogout: () => dispatch({ type: "LOGOUT" }),
      onNotifyExpired: (title, message) => Alert.alert(title, message),
      onNavigateLogin: () => {
        if (navigationRef.isReady()) {
          navigationRef.navigate("Login");
        }
      },
    });
    setUnauthorizedHandler(handleUnauthorized);
    return () => {
      setUnauthorizedHandler(null);
    };
  }, [navigationRef]);

  useEffect(() => {
    const messagingInstance = getMessaging();

    const unsubscribeTokenRefresh = onTokenRefresh(
      messagingInstance,
      async (newToken) => {
        if (user && user.access_token) {
          await registerDevice(newToken, user.access_token);
        }
      },
    );

    const unsubscribeForeground = onMessage(
      messagingInstance,
      async (remoteMessage) => {
        Alert.alert(
          remoteMessage.notification?.title || "Thông báo",
          remoteMessage.notification?.body || "",
        );
      },
    );

    return () => {
      unsubscribeTokenRefresh();
      unsubscribeForeground();
    };
  }, [user]);

  return (
    <GestureHandlerRootView style={styles.root}>
      <SafeAreaProvider>
        <OverlayProvider value={{ style: LIGHT_CHAT_THEME }}>
          <UserContext.Provider value={[user, dispatch]}>
            <PaperProvider theme={theme}>
              <NavigationContainer ref={navigationRef}>
                <Stack.Navigator
                  initialRouteName="HomeScreen"
                  screenOptions={{
                    headerShown: true,
                    headerTitleAlign: "center",
                  }}
                >
                  <Stack.Screen
                    name="HomeScreen"
                    component={Home}
                    options={{ headerShown: false }}
                  />
                  <Stack.Screen
                    options={{ title: "Đặt lịch khám" }}
                    name="Appointment"
                    component={Appointment}
                  />
                  <Stack.Screen
                    options={{ title: "Chuyên khoa" }}
                    name="Specialty"
                    component={Specialty}
                  />
                  <Stack.Screen
                    name="Doctor"
                    options={{ title: "Bác sĩ" }}
                    component={Doctor}
                  />
                  <Stack.Screen
                    options={{ title: "Dịch vụ" }}
                    name="Service"
                    component={Service}
                  />
                  <Stack.Screen
                    options={{ title: "Thanh toán" }}
                    name="Payment"
                    component={Payment}
                  />
                  <Stack.Screen
                    name="ChatStream"
                    options={{ title: "Phòng khám" }}
                    component={ChatStream}
                  />
                  <Stack.Screen
                    name="CallStream"
                    options={{ title: "Phòng khám" }}
                    component={CallStream}
                  />
                  <Stack.Screen
                    options={{ title: "Đăng nhập" }}
                    name="Login"
                    component={Login}
                  />
                  <Stack.Screen
                    options={{ title: "Đăng ký" }}
                    name="Register"
                    component={Register}
                  />
                </Stack.Navigator>
              </NavigationContainer>
            </PaperProvider>
          </UserContext.Provider>
        </OverlayProvider>
      </SafeAreaProvider>
    </GestureHandlerRootView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
});

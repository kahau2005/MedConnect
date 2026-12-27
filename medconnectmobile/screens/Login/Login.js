import { useContext, useState } from "react";
import {
  View,
  Text,
  TextInput,
  TouchableOpacity,
  KeyboardAvoidingView,
  Platform,
  TouchableWithoutFeedback,
  Keyboard,
  Alert,
} from "react-native";
import { Feather } from "@expo/vector-icons";
import { SafeAreaView } from "react-native-safe-area-context";
import { useNavigation } from "@react-navigation/native";
import Style from "./Style";
import Apis, { authApis, endpoint } from "../../configs/Apis";
import LoadingModal from "../../components/LoadingModel/LoadingModel";
import { UserContext } from "../../contexts/UserContext";
import { requestUserPermission } from "../../configs/FCMService";
import { saveUserSession } from "../../configs/SessionStore";

const getLoginErrorMessage = (error) => {
  if (!error?.response) {
    return "Không thể kết nối đến máy chủ. Vui lòng kiểm tra mạng và thử lại.";
  }

  const { status, data } = error.response;
  const oauthError = data?.error;

  if (oauthError === "invalid_grant") {
    return "Tên đăng nhập hoặc mật khẩu không đúng.";
  }
  if (oauthError === "invalid_client" || oauthError === "unauthorized_client") {
    return "Không thể xác thực ứng dụng. Vui lòng thử lại sau.";
  }
  if (status === 429) {
    return "Bạn thao tác quá nhanh. Vui lòng thử lại sau ít phút.";
  }
  if (status >= 500) {
    return "Máy chủ đang gặp sự cố. Vui lòng thử lại sau.";
  }

  const errData = data?.err;
  if (Array.isArray(errData)) {
    return errData[0];
  }
  return errData || data?.detail || "Đăng nhập thất bại. Vui lòng thử lại.";
};

const Login = () => {
  const nav = useNavigation();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);

  const [, dispatch] = useContext(UserContext);

  const getCurrentUserInfo = async (token) => {
    const res = await authApis(token).get(endpoint.currentUser);
    return res.data;
  };

  const handleLogin = async () => {
    setLoading(true);
    try {
      const res = await Apis.post(endpoint.login, {
        username: username,
        password: password,
        grant_type: "password",
      });
      const currentUser = await getCurrentUserInfo(res.data.access_token);
      const userData = {
        ...currentUser,
        access_token: res.data.access_token,
      };
      const saved = await saveUserSession(userData);
      if (!saved) {
        throw new Error("Không thể lưu phiên đăng nhập. Vui lòng thử lại.");
      }
      dispatch({
        type: "LOGIN",
        payload: userData,
      });
      nav.navigate("HomeScreen");
      requestUserPermission(res.data.access_token);
    } catch (error) {
      if (__DEV__) {
        console.error("Login failed:", {
          status: error?.response?.status,
          error: error?.response?.data?.error,
          error_description: error?.response?.data?.error_description,
        });
      }
      Alert.alert("Lỗi", getLoginErrorMessage(error));
    } finally {
      setLoading(false);
    }
  };

  return (
    <SafeAreaView style={Style.container}>
      <TouchableWithoutFeedback onPress={Keyboard.dismiss}>
        <KeyboardAvoidingView
          behavior={Platform.OS === "ios" ? "padding" : "height"}
          style={Style.keyboardView}
        >
          <View style={Style.content}>
            <View style={Style.brandSection}>
              <View style={Style.logoBg}>
                <Feather name="activity" size={32} color="#0066FF" />
              </View>
              <Text style={Style.title}>Chào mừng trở lại!</Text>
              <Text style={Style.subtitle}>
                Đăng nhập để tiếp tục quản lý hồ sơ và đặt lịch khám tại
                MedConnect.
              </Text>
            </View>

            <View style={Style.formSection}>
              <View style={Style.inputGroup}>
                <Text style={Style.inputLabel}>Tên đăng nhập / Email</Text>
                <View style={Style.inputContainer}>
                  <Feather
                    name="mail"
                    size={20}
                    color="#9CA3AF"
                    style={Style.inputIcon}
                  />
                  <TextInput
                    style={Style.input}
                    placeholder="Nhập tên đăng nhập của bạn"
                    placeholderTextColor="#9CA3AF"
                    autoCapitalize="none"
                    value={username}
                    onChangeText={setUsername}
                  />
                </View>
              </View>

              <View style={Style.inputGroup}>
                <Text style={Style.inputLabel}>Mật khẩu</Text>
                <View style={Style.inputContainer}>
                  <Feather
                    name="lock"
                    size={20}
                    color="#9CA3AF"
                    style={Style.inputIcon}
                  />
                  <TextInput
                    style={Style.input}
                    placeholder="Nhập mật khẩu"
                    placeholderTextColor="#9CA3AF"
                    secureTextEntry={!showPassword}
                    value={password}
                    onChangeText={setPassword}
                  />
                  <TouchableOpacity
                    style={Style.eyeBtn}
                    onPress={() => setShowPassword(!showPassword)}
                  >
                    <Feather
                      name={showPassword ? "eye" : "eye-off"}
                      size={20}
                      color="#9CA3AF"
                    />
                  </TouchableOpacity>
                </View>
              </View>

              <TouchableOpacity
                style={Style.loginBtn}
                activeOpacity={0.8}
                onPress={handleLogin}
              >
                <Text style={Style.loginBtnText}>Đăng nhập</Text>
              </TouchableOpacity>
            </View>

            <View style={Style.registerRow}>
              <Text style={Style.registerText}>Chưa có tài khoản? </Text>
              <TouchableOpacity onPress={() => nav.navigate("Register")}>
                <Text style={Style.registerLink}>Đăng ký ngay</Text>
              </TouchableOpacity>
            </View>
          </View>
        </KeyboardAvoidingView>
      </TouchableWithoutFeedback>
      {loading && <LoadingModal />}
    </SafeAreaView>
  );
};

export default Login;

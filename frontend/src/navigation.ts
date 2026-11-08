import { Platform } from "react-native";

// NativeTabs (liquid glass) only on iOS 26+; older iOS, Android and web use the classic JS Tabs.
export const usesNativeTabs = Platform.OS === "ios" && parseInt(String(Platform.Version), 10) >= 26;

import 'package:flutter/services.dart';

/// 系统相选取图。安卓侧走 ACTION_GET_CONTENT，不引 image_picker，
/// 返回的是一张已经落到 cacheDir 的本地文件路径（不是 content:// URI）。
class AvatarPicker {
  static const MethodChannel _ch = MethodChannel('shihai/picker');

  static Future<String?> pickImage() async {
    try {
      return await _ch.invokeMethod<String>('pickImage');
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }
}

import 'package:flutter/material.dart';

import 'zhizhang/ui/zhizhang_page.dart';

/// 第一轮离线核验。用 tool/zhizhang_offline/build.ps1 构建独立安装包。
void main() {
  runApp(
    MaterialApp(
      title: '知帐离线核验',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xff465bbc)),
      ),
      home: const ZhizhangPage(),
    ),
  );
}

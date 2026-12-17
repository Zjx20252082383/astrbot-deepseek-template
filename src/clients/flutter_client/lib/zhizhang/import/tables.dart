import 'dart:convert';
import 'dart:io' as io;
import 'dart:typed_data';

import 'package:archive/archive.dart';
import 'package:csv/csv.dart';
import 'package:gbk_codec/gbk_codec.dart';
import 'package:xml/xml.dart';

typedef TableRow = ({int line, List<String> cells, Set<int> numericColumns});
const maxFileBytes = 8 * 1024 * 1024;

/// 仅在内存读取，外部文件里的路径、公式、超链接都不执行。
List<TableRow> readTable(Uint8List bytes) {
  if (bytes.isEmpty || bytes.length > maxFileBytes) {
    throw const FormatException('文件为空或超过 8 MiB');
  }
  try {
    if (bytes.length >= 4 && bytes[0] == 80 && bytes[1] == 75) {
      return _xlsx(bytes);
    }
    String text;
    try {
      text = utf8.decode(bytes);
    } on FormatException {
      text = _decodeGbk(bytes);
    }
    if (text.contains('\x00')) throw const FormatException();
    text = text.replaceAll('\r\n', '\n').replaceAll('\r', '\n');
    const csv = CsvToListConverter(
      eol: '\n',
      shouldParseNumbers: false,
      allowInvalid: false,
    );
    final rows = <TableRow>[];
    var line = 1;
    for (final row in csv.convert<String>(text)) {
      if (row.length > 128 || rows.length >= 30000) {
        throw const FormatException();
      }
      rows.add((
        line: line,
        cells: row.map((s) => s.trim()).toList(),
        numericColumns: const <int>{},
      ));
      line += 1 + row.fold<int>(0, (n, s) => n + '\n'.allMatches(s).length);
    }
    return rows;
  } catch (_) {
    // 解析器异常可能带有单元格或源字节，绝不向上传递。
    throw const FormatException('无法安全读取，请提供未加密的单表 XLSX 或 UTF-8/GBK CSV');
  }
}

// 按完整双字节边界分块，限制大文件解码时的字符串拼接开销。
String _decodeGbk(Uint8List bytes) {
  final result = StringBuffer();
  var start = 0;
  while (start < bytes.length) {
    var end = start;
    while (end < bytes.length && end - start < 2048) {
      end += bytes[end] < 128 ? 1 : 2;
    }
    if (end > bytes.length) throw const FormatException();
    final text = gbk_bytes.decode(Uint8List.sublistView(bytes, start, end));
    final encoded = gbk_bytes.encode(text);
    if (encoded.length != end - start) throw const FormatException();
    for (var i = 0; i < encoded.length; i++) {
      if (encoded[i] != bytes[start + i]) throw const FormatException();
    }
    result.write(text);
    start = end;
  }
  return result.toString();
}

class _BoundedBytes implements Sink<List<int>> {
  _BoundedBytes(this.limit);
  final int limit;
  final bytes = BytesBuilder(copy: false);
  @override
  void add(List<int> chunk) {
    if (bytes.length + chunk.length > limit) throw const FormatException();
    bytes.add(chunk);
  }

  @override
  void close() {}
}

List<TableRow> _xlsx(Uint8List bytes) {
  final directory = ZipDirectory()..read(InputMemoryStream(bytes));
  final files = {for (final f in directory.fileHeaders) f.filename: f};
  if (files.length != directory.fileHeaders.length || files.length > 256) {
    throw const FormatException();
  }
  XmlDocument read(String name) {
    final f = files[name]!;
    if (f.uncompressedSize > 12 * 1024 * 1024 ||
        f.generalPurposeBitFlag.isOdd) {
      throw const FormatException();
    }
    final raw = f.file!.getRawContent();
    final out = _BoundedBytes(f.uncompressedSize);
    if (f.compressionMethod == 8) {
      io.ZLibDecoder(raw: true).startChunkedConversion(out)
        ..add(raw)
        ..close();
    } else if (f.compressionMethod == 0) {
      out.add(raw);
    } else {
      throw const FormatException();
    }
    final data = out.bytes.takeBytes();
    if (data.length != f.uncompressedSize || getCrc32(data) != f.crc32) {
      throw const FormatException();
    }
    final xml = utf8.decode(data);
    if (xml.contains('<!DOCTYPE') || xml.contains('<!ENTITY')) {
      throw const FormatException();
    }
    return XmlDocument.parse(xml);
  }

  final sheet = files.keys
      .where((s) => RegExp(r'^xl/worksheets/[^/]+\.xml$').hasMatch(s))
      .single;
  if (files.containsKey('xl/workbook.xml')) {
    final workbook = read('xl/workbook.xml');
    if (workbook
        .findAllElements('workbookPr')
        .any((e) => {'1', 'true'}.contains(e.getAttribute('date1904')))) {
      throw const FormatException();
    }
  }
  String richText(XmlElement cell) =>
      cell.findAllElements('t').map((t) => t.innerText).join();
  final strings = files.containsKey('xl/sharedStrings.xml')
      ? read('xl/sharedStrings.xml')
            .findAllElements('si')
            .map(richText)
            .toList()
      : <String>[];
  final rows = <TableRow>[];
  final ref = RegExp(r'^([A-Z]{1,2})[0-9]+$');
  for (final row in read(sheet).findAllElements('row')) {
    final line = int.parse(row.getAttribute('r')!);
    if (line <= 0 ||
        (rows.isNotEmpty && line <= rows.last.line) ||
        rows.length >= 30000) {
      throw const FormatException();
    }
    final cells = <String>[];
    final numericColumns = <int>{};
    for (final cell in row.findElements('c')) {
      if (cell.getElement('f') != null) throw const FormatException();
      final column = ref.firstMatch(cell.getAttribute('r')!)!.group(1)!;
      final index = column.codeUnits.fold<int>(0, (n, c) => 26 * n + c - 64);
      if (index > 128 || index <= cells.length) throw const FormatException();
      while (cells.length < index - 1) {
        cells.add('');
      }
      final v = cell.getElement('v')?.innerText ?? '';
      if ((cell.getAttribute('t') ?? 'n') == 'n') numericColumns.add(index - 1);
      final value = switch (cell.getAttribute('t')) {
        'inlineStr' => richText(cell),
        's' => strings[int.parse(v)],
        'e' => throw const FormatException(),
        _ => v,
      };
      cells.add(value.trim());
    }
    rows.add((line: line, cells: cells, numericColumns: numericColumns));
  }
  return rows;
}

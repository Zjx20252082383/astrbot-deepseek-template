part of 'controller.dart';

enum SendChoice { cancel, once, remember }

typedef ConsultPreview = Future<SendChoice> Function(
  String recipient,
  String body,
);

// Older services could put internal tool envelopes in the reply. Keep the
// encrypted record intact. Only show and resend the surrounding prose.
final _toolStart = RegExp(
  r'<\s*/?\s*(?:[|｜∣︱]\s*){1,2}DSML',
  caseSensitive: false,
);
final _toolEnd = RegExp(
  r'</\s*(?:[|｜∣︱]\s*){1,2}DSML(?:\s*[|｜∣︱]){1,2}\s*tool_calls\s*>',
  caseSensitive: false,
);

final _possibleToolStart = RegExp(
  r'<\s*/?\s*(?:[|｜∣︱]\s*){0,2}(?:D|DS|DSM)?$',
  caseSensitive: false,
);

// An older server may split a marker over multiple deltas. Stop the live
// preview at the marker and render all valid prose from the final frame.
void Function(String) _previewProse(void Function(String) emit) {
  var tail = '';
  var paused = false;
  return (part) {
    if (paused) return;
    final text = tail + part;
    final marker = text.indexOf(_toolStart);
    paused = marker >= 0;
    final end = paused
        ? marker
        : _possibleToolStart.firstMatch(text)?.start ?? text.length;
    tail = paused ? '' : text.substring(end);
    if (end > 0) emit(text.substring(0, end));
  };
}

String visibleReply(String raw) {
  var start = raw.indexOf(_toolStart);
  if (start < 0) return raw;
  final text = StringBuffer();
  var offset = 0;
  while (start >= 0) {
    text.write(raw.substring(offset, start));
    final end = _toolEnd.allMatches(raw, start).firstOrNull;
    if (end == null) return text.toString();
    offset = end.end;
    start = raw.indexOf(_toolStart, offset);
  }
  text.write(raw.substring(offset));
  return text.toString();
}

extension _Consultation on Conversation {
  // Only previously approved exchanges from this chat and recipient.
  List<Map<String, String>> _context(Analysis a, int availableBytes) {
    final turns = <Map<String, String>>[];
    for (final record in _active(a)) {
      final sent = record['sent'];
      if (sent is! Map) {
        continue;
      }
      if (sent['recipient'] != consent.recipient) break;
      // Older clients sometimes displayed a local replacement. Continue
      // from what the user actually saw, never a hidden provider reply.
      if (!const {
        'dialogue',
        'client',
        'accepted',
        'partial',
      }.contains(record['diagnostic']?['stage'])) {
        continue;
      }
      final question = (record['question'] as String).trim();
      final reply = visibleReply(record['message'] as String);
      if (reply.trim().isEmpty) continue;
      final pair = {'question': question, 'reply': reply};
      availableBytes -= utf8.encode(jsonEncode(pair)).length + 1;
      if (availableBytes < 0) break;
      turns.add(pair);
    }
    return turns.reversed.toList();
  }

  Future<
    ({
      Answer answer,
      String source,
      Map<String, dynamic> diagnostic,
      String? sent,
    })
  >
  _consult(
    Analysis a,
    String question,
    Voice voice,
    Future<bool> Function(String, String)? preview,
    ConsultPreview? choose,
    bool Function() current,
    void Function(String) onDelta,
  ) async {
    final groups = _groups(a);
    final id = AnalysisArchive.id();
    String? sent;

    result(Answer answer, String source, String stage, String reason) => (
      answer: answer,
      source: source,
      diagnostic: <String, dynamic>{
        'request_id': id,
        'stage': stage,
        'reason': reason,
      },
      sent: sent,
    );
    failure(String reason, String message) => result(
      Answer(message, [], intent: 'unknown'),
      'AI 对话 · 未收到回答',
      'error',
      reason,
    );
    final data = {
      'type': 'consult',
      'format': 'dialogue',
      'request_id': id,
      'version': a.now.version,
      'month': period(a.now.month),
      'basis': a.daily ? 'daily' : 'total',
      'platform': scopeName(a.platform),
      'topic': 'all',
      'voice': voice.name,
      'question': question,
      'context': <Map<String, String>>[],
      'constraints': const <String, dynamic>{},
      if (a.warning.isNotEmpty) 'incomplete': true,
      'metrics': [
        for (final e in groups.entries)
          if (e.value.count > 0)
            {'code': e.key, 'amount': e.value.amount, 'count': e.value.count},
      ],
    };
    final available = 524288 - utf8.encode(jsonEncode(data)).length;
    if (available < 0) {
      return result(
        Answer('内容超出连接容量，请分开发送。', [], intent: 'clarify'),
        '本地分析 · 未发送',
        'local',
        'size',
      );
    }
    data['context'] = _context(a, available);
    final body = jsonEncode(data);
    final who = consent.recipient;
    final scope = _permissionScope(a);
    bool active() =>
        current() &&
        allowed &&
        who == consent.recipient &&
        _permissionScope(a) == scope;
    final approved = remembered(a)
        ? SendChoice.once
        : choose != null
        ? await choose(who, body)
        : preview != null && await preview(who, body)
        ? SendChoice.once
        : SendChoice.cancel;
    if (approved == SendChoice.cancel || !active()) {
      return result(
        Answer('已取消发送。', [], intent: 'unknown'),
        '本地分析 · 未发送',
        'cancel',
        'not_sent',
      );
    }
    if (approved == SendChoice.remember) {
      await book.archive.authorize(scope, book.version, active);
      if (!active() || !remembered(a)) {
        return failure('revoked', '授权已撤销。');
      }
    }
    final Map<String, dynamic> response;
    try {
      sent = body;
      response = await _send(body, active, onDelta: _previewProse(onDelta));
    } on AnalysisFailure catch (error) {
      return failure(error.name, error.label);
    } on TimeoutException {
      return failure('timeout', '等待回答超时，请重试。');
    } catch (_) {
      return failure('connection', '连接中断，请检查知帐服务后重试。');
    }
    if (!active() ||
        response['version'] != a.now.version ||
        response['request_id'] != id) {
      return failure('protocol', '服务返回的回答与本次提问不匹配。');
    }
    final raw = response['reply'];
    final reply = raw is String ? visibleReply(raw) : '';
    if (reply.trim().isEmpty) {
      return failure('structure', '服务没有返回回答，请重试。');
    }
    return result(
      Answer(reply, [a.current.evidence(a.basis)], intent: 'reviewSpend'),
      '$name · AI 辅助',
      'dialogue',
      'ok',
    );
  }
}

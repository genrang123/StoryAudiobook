from __future__ import annotations

import time

import pytest

from story_audiobook.pipeline.sentences import numbered_sentences


def _assert_contract(text: str, out: list[dict]) -> list[str]:
    assert out == numbered_sentences(text)
    assert [row['id'] for row in out] == list(range(1, len(out) + 1))
    for row in out:
        assert type(row['id']) is int
        assert isinstance(row['text'], str)
        assert row['text'] != ''
    assert ''.join(row['text'] for row in out) == text
    return [row['text'] for row in out]


def test_empty_and_whitespace_only():
    assert numbered_sentences('') == []
    for ws in (' ', '   \t  ', '\n\n', '\r\n \t \r\n'):
        parts = _assert_contract(ws, numbered_sentences(ws))
        assert parts == [ws]


def test_preserves_repeated_sentences_and_whitespace():
    text = '  \n\nLan.\nLan. “回来！”\r\n\r\nLan.\t \n\n  '
    parts = _assert_contract(text, numbered_sentences(text))
    assert parts == ['  \n\nLan.\n', 'Lan. ', '“回来！”\r\n\r\n', 'Lan.\t \n\n  ']

    repeated = 'Run. Run. Run.'
    assert _assert_contract(repeated, numbered_sentences(repeated)) == ['Run. ', 'Run. ', 'Run.']


def test_en_prose_paragraphs_and_abbreviations():
    text = (
        'Rain kept time on the tin roof. At the kitchen table, Nora set down the key.\n\n'
        '“Just to the gate, Mum. Mr. Bell said he\'d wait there.”\n\n'
        'Dr. A. B. Smith met John F. Kennedy at 8 a.m. in the U.S. capital, '
        'e.g. near St. Paul.\n'
        'We visited the U.S. Then we walked home.\n\n'
        '1. First item costs $3.14 at example.com.\n'
        '2. Second item (Wait! Really?) and left.\n'
        'He paused (Wait!) Next day came.'
    )
    parts = _assert_contract(text, numbered_sentences(text))
    assert parts == [
        'Rain kept time on the tin roof. ',
        'At the kitchen table, Nora set down the key.\n\n',
        '“Just to the gate, Mum. ',
        'Mr. Bell said he\'d wait there.”\n\n',
        'Dr. A. B. Smith met John F. Kennedy at 8 a.m. in the U.S. capital, e.g. near St. Paul.\n',
        'We visited the U.S. ',
        'Then we walked home.\n\n',
        '1. First item costs $3.14 at example.com.\n',
        '2. Second item (Wait! Really?) and left.\n',
        'He paused (Wait!) ',
        'Next day came.',
    ]


def test_single_newline_line_wrap_not_split():
    wrapped = 'He walked slowly down the\ndark corridor toward the door.'
    assert _assert_contract(wrapped, numbered_sentences(wrapped)) == [wrapped]


def test_ellipsis_and_mixed_terminal_punctuation():
    text = 'Wait... no. He hesitated... Then he yelled?! Yes!'
    parts = _assert_contract(text, numbered_sentences(text))
    assert parts == ['Wait... no. ', 'He hesitated... ', 'Then he yelled?! ', 'Yes!']


def test_vietnamese_punctuation_abbreviations_and_diacritics():
    text = (
        'Mưa gõ lộp bộp trên mái hiên. Bà Hạnh khép ô, đặt chìa khóa lên bàn.\n\n'
        '“Con để đèn sáng đợi mẹ à?”\n\n'
        '“Không ạ. Con để đèn cho chú Gác Cổng ở TP. Hồ Chí Minh.”\n\n'
        'TS. An hỏi: «Cậu đi đâu?» Anh đáp: “Tôi về.”'
    )
    parts = _assert_contract(text, numbered_sentences(text))
    assert parts == [
        'Mưa gõ lộp bộp trên mái hiên. ',
        'Bà Hạnh khép ô, đặt chìa khóa lên bàn.\n\n',
        '“Con để đèn sáng đợi mẹ à?”\n\n',
        '“Không ạ. ',
        'Con để đèn cho chú Gác Cổng ở TP. Hồ Chí Minh.”\n\n',
        'TS. An hỏi: ',
        '«Cậu đi đâu?» ',
        'Anh đáp: ',
        '“Tôi về.”',
    ]


def test_cjk_punctuation_quotes_and_ellipsis():
    text = (
        '雨点敲着院里的青瓦。沈姨把茶倒进花盆。\n\n'
        '“小满，钥匙呢？”沈姨问道。\n\n'
        '他犹豫了一下……他怎么了？\n\n'
        '她说：“陆师傅！是您吗？”然后笑了。\n\n'
        '「はい」と彼は言った。『本当ですか？』と聞いた。'
    )
    parts = _assert_contract(text, numbered_sentences(text))
    assert parts == [
        '雨点敲着院里的青瓦。',
        '沈姨把茶倒进花盆。\n\n',
        '“小满，钥匙呢？”',
        '沈姨问道。\n\n',
        '他犹豫了一下……他怎么了？\n\n',
        '她说：',
        '“陆师傅！',
        '是您吗？”',
        '然后笑了。\n\n',
        '「はい」',
        'と彼は言った。',
        '『本当ですか？』',
        'と聞いた。',
    ]


def test_splits_quoted_dialogue_including_straight_double_quotes():
    text = (
        'He paused. "Wait," she said, "I forgot my key!" Then they ran.\n\n'
        '"Don\'t go," Tom\'s sister whispered. "It\'s late."\n\n'
        'She asked, "Why?" He answered: "Because."\n\n'
        '“Yes”, she said. “He told me, "Run!" and I ran.”\n\n'
        '“He said, ‘Stop!’ and ran.” “Hello.” “Hi.”'
    )
    parts = _assert_contract(text, numbered_sentences(text))
    assert parts == [
        'He paused. ',
        '"Wait," ',
        'she said, ',
        '"I forgot my key!" ',
        'Then they ran.\n\n',
        '"Don\'t go," ',
        'Tom\'s sister whispered. ',
        '"It\'s late."\n\n',
        'She asked, ',
        '"Why?" ',
        'He answered: ',
        '"Because."\n\n',
        '“Yes”, ',
        'she said. ',
        '“He told me, "Run!" and I ran.”\n\n',
        '“He said, ‘Stop!’ and ran.” ',
        '“Hello.” ',
        '“Hi.”',
    ]


def test_non_dialogue_quotes_and_measurements_stay_intact():
    text = (
        'The "old" house stood there. '
        'Nobody called him "Little Fox". '
        'He bought a 5" screen and a 5"x7" frame.'
    )
    parts = _assert_contract(text, numbered_sentences(text))
    assert parts == [
        'The "old" house stood there. ',
        'Nobody called him "Little Fox". ',
        'He bought a 5" screen and a 5"x7" frame.',
    ]


def test_unclosed_quote_does_not_corrupt_following_paragraph():
    text = '"First paragraph without closing quote.\n\n"Second," she said.'
    parts = _assert_contract(text, numbered_sentences(text))
    assert parts == [
        '"First paragraph without closing quote.\n\n',
        '"Second," ',
        'she said.',
    ]


def test_unicode_nfd_non_bmp_emoji_and_fullwidth_spaces():
    nfd_vi = 'Co\u0302 ho\u0309i: \u201c\u0110i \u0111a\u0302u?\u201d'
    non_bmp = '🍂\n“Who goes \U00020000?”\n\n第一句。\n\u3000\u3000第二句。'
    assert _assert_contract(nfd_vi, numbered_sentences(nfd_vi)) == [
        'Co\u0302 ho\u0309i: ',
        '\u201c\u0110i \u0111a\u0302u?\u201d',
    ]
    assert _assert_contract(non_bmp, numbered_sentences(non_bmp)) == [
        '🍂\n',
        '“Who goes \U00020000?”\n\n',
        '第一句。\n\u3000\u3000',
        '第二句。',
    ]


@pytest.mark.parametrize(
    'text',
    [
        '"' * 50_000,
        '.' * 50_000,
        '“' * 25_000 + 'a.',
        '‘' * 25_000 + '»' * 25_000,
        'Word. ' * 10_000,
    ],
)
def test_linear_time_on_pathological_inputs(text: str):
    start = time.monotonic()
    out = numbered_sentences(text)
    elapsed = time.monotonic() - start
    assert elapsed < 1.0
    _assert_contract(text, out)

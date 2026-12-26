"""Tests for shared handout multimodal message content construction."""
import base64
import unittest

from src.ai.handouts import InvalidHandout, message_content


class HandoutMessageContentTests(unittest.TestCase):
    def test_no_attachments_returns_prompt(self):
        prompt = '检索相关页面'
        self.assertEqual(message_content(prompt), prompt)
        self.assertEqual(message_content(prompt, None), prompt)
        self.assertEqual(message_content(prompt, {}), prompt)
        self.assertEqual(message_content(prompt, {}, text_only=True), prompt)

    def test_text_only_pages_preserve_utf8_names_and_newlines(self):
        prompt = '补充讲义'
        files = {
            '第1页.txt': '第一行\n第二行'.encode('utf-8'),
            'page-2.txt': '定理 A'.encode('utf-8'),
        }
        expected = '补充讲义\n\n第1页.txt\n第一行\n第二行\n\npage-2.txt\n定理 A'
        self.assertEqual(message_content(prompt, files, text_only=True), expected)
        self.assertEqual(message_content(prompt, files, text_only=False), expected)

    def test_mixed_content_preserves_order_and_jpeg_data_uri(self):
        prompt = '对照原页'
        img_bytes = b'\xff\xd8\xff\xe0test-jpeg'
        expected_url = 'data:image/jpeg;base64,' + base64.b64encode(img_bytes).decode('ascii')
        files = {
            'page-1.txt': '文字页内容'.encode('utf-8'),
            'page-2.jpg': img_bytes,
            'page-3.txt': '续页'.encode('utf-8'),
        }
        content = message_content(prompt, files, text_only=False)
        self.assertEqual(content, [
            {'type': 'text', 'text': '对照原页'},
            {'type': 'text', 'text': 'page-1.txt\n文字页内容'},
            {'type': 'text', 'text': 'page-2.jpg'},
            {'type': 'image_url', 'image_url': {'url': expected_url}},
            {'type': 'text', 'text': 'page-3.txt\n续页'},
        ])

    def test_text_only_rejects_image_attachment(self):
        with self.assertRaisesRegex(InvalidHandout, '所选模式只允许发送文字。'):
            message_content('提示', {'page-1.txt': b'ok', 'page-2.jpg': b'\xff\xd8'}, text_only=True)

    def test_text_only_rejects_non_txt_attachment(self):
        with self.assertRaises(InvalidHandout):
            message_content('提示', {'page-1.png': b'\x89PNG'}, text_only=True)


if __name__ == '__main__':
    unittest.main()

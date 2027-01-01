import unittest

from matrix_alice.core.dialogue.voice_markup import (
    TTS_LIMIT,
    WORKING_SILENCE,
    WORKING_SOUND,
    build_tts,
    parse_pronunciations,
    punctuate_lines,
)


class VoiceMarkupTests(unittest.TestCase):
    def test_pauses_between_sentences(self):
        self.assertEqual(build_tts("Раз. Два."), "Раз. sil <[200]> Два.")

    def test_nothing_to_add_means_no_tts(self):
        self.assertEqual(build_tts("Готово"), "")

    def test_outside_markup_is_removed(self):
        speech = build_tts('Текст <speaker audio="x.opus"> со страницы <[5000]>')
        self.assertNotIn("<", speech)

    def test_leading_sound_is_kept(self):
        self.assertTrue(
            build_tts(WORKING_SOUND + "Секунду, делаю.").startswith(WORKING_SOUND)
        )

    def test_only_the_exact_internal_silence_marker_passes_through(self):
        self.assertEqual(WORKING_SILENCE, "sil <[100]>")
        self.assertEqual(build_tts(WORKING_SILENCE), WORKING_SILENCE)

    def test_pause_markup_outside_the_exact_marker_is_sanitized(self):
        for text in (
            " " + WORKING_SILENCE,
            WORKING_SILENCE + " ",
            "Текст " + WORKING_SILENCE,
            "sil <[5000]>",
        ):
            with self.subTest(text=text):
                speech = build_tts(text)
                self.assertNotIn("<", speech)
                self.assertNotEqual(speech, WORKING_SILENCE)

    def test_pronunciations_replace_whole_words(self):
        words = parse_pronunciations("# hint\nDocker = д+окер\nplain line\n")
        self.assertEqual(
            build_tts("docker и Dockerfile", words), "д+окер и Dockerfile"
        )

    def test_too_long_speech_falls_back_to_text(self):
        self.assertEqual(build_tts("Да. " * TTS_LIMIT), "")

    def test_list_lines_get_a_stop(self):
        self.assertEqual(punctuate_lines("молоко\nхлеб!"), "молоко.\nхлеб!")


if __name__ == "__main__":
    unittest.main()

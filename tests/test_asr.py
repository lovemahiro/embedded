"""Tests for ASR failure handling without native models."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"orange-hall"))
import asr_plus


class ASR(unittest.TestCase):
    def test_priority_and_correction(self):
        old, new, terms = Mock(), Mock(), Mock()
        new.name = "sensevoice"
        new.decode.return_value = "成绩蛋"
        terms.fix.return_value = "成绩单"
        result = asr_plus.transcribe(dict(final=new,asr=old,terms=terms),b"pcm")
        self.assertEqual(result, dict(text="成绩单",engine="sensevoice",corrected=True))
        old.decode.assert_not_called()

    def test_fallback(self):
        old, new = Mock(), Mock()
        old.decode.return_value = "学生证"
        new.decode.side_effect = [RuntimeError(), ""]
        for models in [dict(asr=old),dict(asr=old,final=new),dict(asr=old,final=new)]:
            self.assertEqual(asr_plus.transcribe(models,b"pcm")["engine"],"vosk")
        self.assertEqual(old.decode.call_count,3)

    def test_disabled(self):
        with self.assertRaises(RuntimeError):
            asr_plus.transcribe({},b"pcm")


if __name__=="__main__":
    unittest.main()

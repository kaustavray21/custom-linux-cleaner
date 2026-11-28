import json
import os
import tempfile
import unittest
from unittest import mock

from disk_cleaner import models
from tests.helpers import write


def manifest(root, model, tag, layers):
    path = os.path.join(root, "manifests", "registry.ollama.ai", "library", model, tag)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump({"layers": [{"digest": d, "size": s} for d, s in layers]}, fh)
    for d, s in layers:
        write(os.path.join(root, "blobs", d.replace(":", "-")), 10)


class OllamaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "ollama")
        manifest(self.root, "llama3", "8b", [("sha256:aaa", 4000), ("sha256:shared", 100)])
        manifest(self.root, "llama3", "8b-instruct", [("sha256:bbb", 4100), ("sha256:shared", 100)])
        # Never see or call the real Ollama in tests.
        self.patches = [mock.patch.object(models, "ollama_roots", return_value=[self.root]),
                        mock.patch.object(models.shutil, "which", return_value=None)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_list(self):
        found = {m["name"]: m for m in models.ollama_models()}
        self.assertEqual(set(found), {"llama3:8b", "llama3:8b-instruct"})
        self.assertEqual(found["llama3:8b"]["size"], 4100)
        self.assertEqual(found["llama3:8b"]["freed_if_deleted"], 4000)

    def test_delete_keeps_shared_layers(self):
        models.delete_ollama_model("llama3:8b", self.root)
        blobs = set(os.listdir(os.path.join(self.root, "blobs")))
        self.assertEqual(blobs, {"sha256-bbb", "sha256-shared"})
        self.assertEqual([m["name"] for m in models.ollama_models()], ["llama3:8b-instruct"])

    def test_unknown_root_refused(self):
        with self.assertRaises(ValueError):
            models.delete_ollama_model("llama3:8b", "/somewhere/else")


if __name__ == "__main__":
    unittest.main()

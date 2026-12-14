"""No GPU, network or model weights needed."""
import unittest

import numpy as np

from scripts.eval_layers import layers
from scripts.retrieval_probes import fixture


class LayerTests(unittest.TestCase):
    def test_independent_weights_and_shared_titles(self):
        data = fixture()
        title = data['lectures'][0]['title']
        passages = [dict(lecture_id='d0', text=text, path=['章节']) for text in ('正文', '例题')]
        batches = []

        def encode(values):
            batches.append(values)
            return np.array([[1., 0.] if text in ('正文', '例题') else [0., 1.] for text in values])

        scores = layers(data, passages, encode)
        self.assertEqual(len(batches[0]), 2)
        self.assertIn(title, batches[2][0])
        self.assertIn('章节', batches[2][0])
        np.testing.assert_allclose(scores['C'], [[.75, .25], [.75, .25]])

    def test_probes_have_literal_evidence(self):
        data = fixture()
        summaries = {row['id']: row['summary'] for row in data['lectures']}
        for q in data['questions']:
            for target in q['expected_targets']:
                self.assertIn(target['evidence_substrings'][0], summaries[target['lecture_id']])

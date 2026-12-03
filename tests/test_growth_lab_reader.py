import json

import growth_lab_reader as lab


def write(tmp_path, data):
    path = tmp_path / 'shotsnip.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    return path


def test_missing_or_broken_file_changes_nothing(tmp_path):
    assert lab.assign({}, tmp_path / 'none.json') is None
    assert lab.prompt_note({'test': 'x', 'arm': 'variant'}, tmp_path / 'none.json') == ''
    assert lab.weights(write(tmp_path, ['not', 'a', 'dict'])) is None


def test_arms_alternate_and_stop_at_the_test_size(tmp_path):
    path = write(tmp_path, {'style': {'active': {'id': 'gs-1', 'instruction': 'End the title on the punchline.', 'posts': 4},
                                      'learned': [{'instruction': 'Keep titles under 40 characters.'}]}})
    assert [lab.assign({'gs-1': n}, path)['arm'] for n in range(4)] == ['variant', 'control', 'variant', 'control']
    assert lab.assign({'gs-1': 4}, path) is None
    variant = lab.prompt_note({'test': 'gs-1', 'arm': 'variant'}, path)
    control = lab.prompt_note({'test': 'gs-1', 'arm': 'control'}, path)
    assert 'punchline' in variant and 'under 40' in variant
    assert 'punchline' not in control and 'under 40' in control


def test_weights_are_bounded(tmp_path):
    assert lab.weights(write(tmp_path, {'mix': {'weights': {'animals': 2, 'kids': 1, 'fails': 1}}})) == {'animals': 2, 'kids': 1, 'fails': 1}
    assert lab.weights(write(tmp_path, {'mix': {'weights': {'animals': 9, 'kids': 0}}})) is None

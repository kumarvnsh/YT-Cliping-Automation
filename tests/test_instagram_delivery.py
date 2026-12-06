from types import SimpleNamespace
import pytest
import instagram_delivery as delivery


def response(status, body=None, headers=None):
    return SimpleNamespace(status_code=status,json=lambda:body or {},headers=headers or {})


def setup(monkeypatch, *, upload_status=201, download_host='release-assets.githubusercontent.com', cleanup_status=204):
    monkeypatch.setattr(delivery.shutil,'which',lambda name:'gh')
    monkeypatch.setattr(delivery.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=0,stdout='secret-token'))
    calls=[]
    def post(url,**kw):
        calls.append((url,kw))
        if url.startswith(delivery.API):
            assert kw['json']['draft'] is True
            return response(201,{'id':123})
        return response(upload_status,{'id':456})
    monkeypatch.setattr(delivery.requests,'post',post)
    monkeypatch.setattr(delivery.requests,'get',lambda *a,**k:response(302,headers={'Location':f'https://{download_host}/video.mp4?sig=private'}))
    deleted=[]
    monkeypatch.setattr(delivery.requests,'delete',lambda url,**kw:deleted.append(url) or response(cleanup_status))
    return calls,deleted


def test_delivery_is_an_unpublished_draft_removed_after_processing(monkeypatch):
    calls,deleted=setup(monkeypatch)
    with delivery.hosted_video(b'mp4') as url:
        assert url.startswith('https://release-assets.githubusercontent.com/')
        assert deleted==[]
    assert calls[1][1]['data']==b'mp4'
    assert deleted==[f'{delivery.API}/repos/{delivery.REPO}/releases/123']


def test_failed_upload_still_removes_draft_and_does_not_leak_credentials(monkeypatch):
    _,deleted=setup(monkeypatch,upload_status=500)
    with pytest.raises(RuntimeError) as error:
        with delivery.hosted_video(b'mp4'):
            pytest.fail('Upload did not succeed')
    assert 'secret-token' not in str(error.value)
    assert deleted


def test_unexpected_download_host_is_rejected_and_cleaned_up(monkeypatch):
    _,deleted=setup(monkeypatch,download_host='evil.test')
    with pytest.raises(RuntimeError,match='temporary download URL'):
        with delivery.hosted_video(b'mp4'):
            pytest.fail('Unsafe download host')
    assert deleted


def test_processing_failure_removes_draft_and_cleanup_cannot_mask_outcome(monkeypatch):
    _,deleted=setup(monkeypatch,cleanup_status=500)
    with pytest.raises(ValueError,match='processing failed'):
        with delivery.hosted_video(b'mp4'):
            raise ValueError('processing failed')
    assert deleted

import json
from pathlib import Path

import pytest
from PIL import Image
from poster_agent import food_pilot
from poster_agent.core import PosterError, write_json, read_json


def pilot(tmp_path):
    source=tmp_path/'source.png'; Image.new('RGB',(400,400)).save(source)
    brief=tmp_path/'brief.json';write_json(brief,{'workflow':'B','dna':['SYNTHETIC TEST ONLY']})
    job=tmp_path/'job';food_pilot.initialize(source,brief,job)
    return job


def test_pilot_requires_a_visual_pass_before_b(tmp_path):
    job=pilot(tmp_path)
    with pytest.raises(PosterError,match='Current A'):
        food_pilot.render(job,tmp_path,'primary',tmp_path/'unused',True,3)


def test_pilot_unknown_attempt_cannot_be_resent(tmp_path):
    job=pilot(tmp_path);m=read_json(job/'pilot.json')
    m['renders']['A']={'status':'OUTCOME_UNKNOWN'};write_json(job/'pilot.json',m)
    with pytest.raises(PosterError,match='Attempt already recorded'):
        food_pilot.render(job,tmp_path,'A',tmp_path/'unused',True,3)


def test_pilot_exact_six_blocks_before_request(tmp_path):
    job=pilot(tmp_path);p=tmp_path/'prompt.txt';p.write_text('make beautiful')
    with pytest.raises(PosterError,match='six ordered'):
        food_pilot.render(job,tmp_path,'A',p,True,3)
    assert read_json(job/'pilot.json')['calls']==0


def test_pilot_detects_changed_source(tmp_path):
    job=pilot(tmp_path);(job/'source.jpg').write_bytes(b'changed')
    with pytest.raises(PosterError,match='Source hash changed'):
        food_pilot.render(job,tmp_path,'A',tmp_path/'unused',True,3)


def test_pilot_saves_response_before_download_and_resumes_without_generation(tmp_path,monkeypatch):
    import io
    job=pilot(tmp_path);p=tmp_path/'prompt.txt'
    p.write_text('\n'.join('## A%d test'%i for i in range(1,7)))
    write_json(tmp_path/'.local/food-pilot-provider.json',{'base_url':'https://yunwu.ai/v1','model':'fixture','api_key':'fixture','allow_fake_dns':True})
    response=json.dumps({'data':[{'url':'https://cdn.example.com/result'}]}).encode()
    def initial(url,body=None,headers=None,*args,**kw):
        if body:return response,{}
        raise PosterError('download temporarily unavailable')
    monkeypatch.setattr(food_pilot,'http',initial)
    with pytest.raises(PosterError,match='temporarily'):
        food_pilot.render(job,tmp_path,'A',p,True,1)
    assert (job/'A.response.json').read_bytes()==response
    assert read_json(job/'pilot.json')['renders']['A']['status']=='RESPONSE_SAVED'
    def download_only(url,body=None,headers=None,**kw):
        assert body is None and headers is None
        assert kw['fake_dns_hosts']=={'cdn.example.com'}
        b=io.BytesIO();Image.new('RGB',(216,384)).save(b,'PNG');return b.getvalue(),{}
    monkeypatch.setattr(food_pilot,'http',download_only)
    result=food_pilot.download(job,tmp_path,'A')
    assert result['calls']==1 and result['native_4k'] is False


@pytest.mark.parametrize("width", [2159,2161])
def test_one_column_canvas_fix_preserves_provider_pixels(tmp_path,width):
    from poster_agent.core import digest
    job=pilot(tmp_path)
    im=Image.new('RGB',(width,3840),(27,33,41));im.putpixel((103,205),(255,0,0));im.save(job/'A.png')
    m=read_json(job/'pilot.json');m['renders']['A']={'status':'RETURNED','image_hash':digest((job/'A.png').read_bytes()),'actual_size':[width,3840],'native_4k':False}
    write_json(job/'pilot.json',m)
    result=food_pilot.normalize_canvas(job,'A')
    assert result['upscaled'] is False
    with Image.open(job/'A.png') as final:
        assert final.size==(2160,3840)
        common=min(width,2160)
        assert final.crop((0,0,common,3840)).tobytes()==im.crop((0,0,common,3840)).tobytes()
    assert (job/'A.provider.png').exists()
    assert read_json(job/'pilot.json')['renders']['A']['native_4k'] is False

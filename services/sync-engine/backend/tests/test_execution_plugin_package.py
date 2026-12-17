from io import BytesIO
import json
import zipfile
import pytest
from app.execution_plugin_package import MANIFEST, build_package, validate_package

def test_official_package_contract():
    assert validate_package(build_package()) == MANIFEST

@pytest.mark.parametrize('name', ['../plugin.json', '/plugin.json', 'engine.py', 'folder\\plugin.json'])
def test_rejects_executable_and_unsafe_package_paths(name):
    output = BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        archive.writestr('plugin.json', json.dumps(MANIFEST))
        archive.writestr(name, 'not allowed')
    with pytest.raises(ValueError):
        validate_package(output.getvalue())

def test_rejects_unrecognized_runtime():
    output = BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        archive.writestr('plugin.json', json.dumps({**MANIFEST, 'runtime': 'arbitrary-code'}))
    with pytest.raises(ValueError):
        validate_package(output.getvalue())

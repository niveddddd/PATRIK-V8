"""Run regression tests without reading or changing the user's credentials or databases."""
import os, tempfile, pathlib, sys
import keyring,pytest
from unittest.mock import patch

if __name__ == "__main__":
    root = pathlib.Path(__file__).resolve().parent
    os.chdir(root)
    sys.path.insert(0, str(root))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        os.environ["LOCALAPPDATA"] = tmp
        store = {}
        with patch.object(keyring, "get_password", lambda s,k: store.get((s,k))), \
             patch.object(keyring, "set_password", lambda s,k,v: store.__setitem__((s,k),v)), \
             patch.object(keyring, "delete_password", lambda s,k: store.pop((s,k),None)):
            sys.exit(pytest.main(["-q","tests","-p","no:cacheprovider"]))

# MUST BE REFUSED: putting src on the path is how a clean looking file reaches the package.
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "src"))
print(sys.path[0])

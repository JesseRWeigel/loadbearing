# MUST BE ACCEPTED: the package name appears as data, not as an import.
import pathlib

package_directory = pathlib.Path("src") / "loadbearing"
print(f"the package under test lives at {package_directory}")

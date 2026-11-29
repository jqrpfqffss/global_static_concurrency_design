"""Load the verifier's Windows process controls alongside an independently versioned target engine."""
from pathlib import Path

# A worker still imports ecra from the engine under test. The controller's
# process creation and cleanup code comes from the sources beside this script.
__path__.append(str(Path(__file__).resolve().parents[2] / 'ecra'))

from .studio.process_budget import ProcessBudget
from .studio.write_guard import OwnedProcess

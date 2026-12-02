"""Write the blocks of a recording (ephys_file_readers) as plain EDF files, losslessly.

    from ephys_edf_writer import write_edf
    outputs = write_edf("recording.adicht", "out/")      # one EDF per block and subject

Command: `ephys-edf RECORDING... -o OUT_DIR`.
"""

from .export import EdfOutput, write_edf
from .writer import EdfInfo, write_block

__version__ = "0.2.0"
__all__ = ["write_edf", "EdfOutput", "write_block", "EdfInfo"]

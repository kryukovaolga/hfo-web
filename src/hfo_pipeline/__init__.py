"""Batch processing of a folder tree of recordings: discover -> per recording, the enabled
steps (metadata tables, EDF copy, HFO detection) -> run summary and logs.

Each step is also usable on its own: discover (this package), ephys_file_readers (read the
originals), ephys_metadata_extractor (subject, comments, channels), ephys_edf_writer (EDF),
hfo_detect (HFO detection).
"""

__version__ = "0.2.0"

"""Extract the metadata of a recording (ephys_file_readers) and write it as tables:

- <stem>_recording.json  subject (and how it was found), start time, sampling rate, scale;
- <stem>_comments.tsv    the comments written in the original (+ .json describing the columns);
- <stem>_channels.tsv    the channels: units, sampling rate, hardware filters, reference.

    from ephys_metadata_extractor import extract
    outputs = extract("recording.adicht", "out/")

Command: `ephys-metadata RECORDING... -o OUT_DIR`. Tables are tab-separated with one header
row; the comments follow the BIDS events columns.
"""

from .extract import MetadataOutput, extract
from .subject import Subject, subject_of

__version__ = "0.2.0"
__all__ = ["extract", "MetadataOutput", "subject_of", "Subject"]

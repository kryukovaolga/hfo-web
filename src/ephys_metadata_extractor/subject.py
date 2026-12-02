"""Who was recorded: the subject of each block of a recording.

- Neuralynx: the channel-name prefix that groups the channels (`R1 CA1` -> `R1`), i.e. the
  block's group, stored by the acquisition software;
- EDF: the patient field of the header, unless empty or anonymized ("X", "X X X X");
- LabChart: the text of the first comment of the first block, when it is written at the
  very start of the recording (within FIRST_COMMENT_SECONDS) — a convention of the person
  recording, not stored by LabChart as such, so it is reported as an inference;
- otherwise unknown.
"""

from __future__ import annotations

from dataclasses import dataclass

from ephys_file_readers.recording import Block, Recording

FIRST_COMMENT_SECONDS = 5.0      # typed when the recording starts; a later comment is not the name
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Subject:
    id: str
    source: str                  # how it was found (written to recording.json)


def subject_of(rec: Recording, block: Block) -> Subject:
    if block.group:
        return Subject(block.group, "channel-name prefix")
    if rec.format == "edf":
        patient = " ".join(str(block.source.get("Patient", "")).split())
        if patient and set(patient) - set("X "):
            return Subject(patient, "EDF header, patient field")
    if rec.format == "adicht" and rec.blocks:
        first = rec.blocks[0]
        comments = sorted(first.comments, key=lambda c: c.sample)
        if comments and comments[0].sample <= FIRST_COMMENT_SECONDS * first.srate and comments[0].text.strip():
            return Subject(" ".join(comments[0].text.split()),
                           f"first comment of the recording ({comments[0].sample / first.srate:.1f} s), "
                           "inferred: check it")
    return Subject(UNKNOWN, "not found in the file")

import base64
import binascii

import perceivo
from perceivo.primitives import Artifact, ArtifactType, StartInput, StartOutput


@perceivo.start
async def story_start(input: StartInput) -> StartOutput:
    """Read the opening from the uploaded text file, make it the story artifact, and count its words."""
    artifact = input.artifact
    if artifact is None or artifact.type != ArtifactType.FILE:
        raise ValueError("A story file is required: a .txt file with the first lines of a story.")
    name = artifact.file_name or "story file"
    if artifact.file_name and not name.lower().endswith(".txt") and "text/plain" not in (artifact.mime_type or ""):
        raise ValueError(f"{name} is not a text file. Send a .txt file.")

    opening = (await _file_text(artifact.data)).strip()
    if not opening:
        raise ValueError(f"{name} is empty. Write the first lines of a story in it.")

    perceivo.log.info("Story Start: read the file", source_file=name, words=len(opening.split()))
    return StartOutput(
        # The artifact carries the story to the next component.
        artifact=Artifact(type=ArtifactType.TEXT, data=opening),
        # Response data carries facts about it.
        response_data={"words_in_opening": len(opening.split())},
    )


async def _file_text(data) -> str:
    """The file's text. On the platform the upload arrives as a path in this run's
    working storage; a local run passes the bytes. Base64 text is accepted too."""
    if isinstance(data, str) and data.startswith("working/"):
        return (await perceivo.files.working.read(data)).lstrip("\ufeff")
    if isinstance(data, str):
        try:
            data = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            return data
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("The story file is not UTF-8 text. Send a .txt file.") from None

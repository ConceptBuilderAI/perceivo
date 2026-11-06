import perceivo
from perceivo.primitives import Artifact, ArtifactType, EndInput, EndOutput


@perceivo.end
async def the_end(input: EndInput) -> EndOutput:
    """Return the finished story as a text file and a summary of what changed."""
    words_in_opening = input.response_data.get("words_in_opening", 0)
    words_added = input.response_data.get("words_added", 0)

    return EndOutput(
        # The story has travelled as text. The caller gets it back as a file to download.
        artifact=Artifact(
            type=ArtifactType.FILE,
            data=input.artifact.data,
            mime_type="text/plain",
            file_name="finished-story.txt",
        ),
        response_data={
            "total_words": words_in_opening + words_added,
            "words_added": words_added,
            "model": input.response_data.get("model", ""),
        },
    )

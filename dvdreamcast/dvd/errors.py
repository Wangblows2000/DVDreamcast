"""Exceptions of the DVD analysis; the text is shown to the user as is."""


class DvdError(Exception):
    """The disc image cannot be used. str(e) is a sentence for a normal user."""


class DvdCancelled(DvdError):
    """The user stopped the analysis."""


class DvdEncrypted(DvdError):
    """CSS scrambled disc. source is the model.Source with encrypted = True."""

    def __init__(self, text, source=None):
        super().__init__(text)
        self.source = source

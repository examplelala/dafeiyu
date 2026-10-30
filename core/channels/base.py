"""Channel primitives shared by every egress."""


class SendError(RuntimeError):
    """A delivery attempt failed.

    ``uncertain`` means the remote side may have accepted it, so the caller
    must not blindly retry (that is how duplicates happen).
    """

    def __init__(self, message, uncertain=False):
        super().__init__(message)
        self.uncertain = uncertain

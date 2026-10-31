"""Committed facts -> communication decisions; transactional storage is injected."""

class FeedbackFlow:
    def __init__(self, communications, composer, projection=None):
        self.communications, self.composer, self.projection = communications, composer, projection

    def process(self, run_id=None, limit=100):
        return self.communications.repository.consume_results(self.composer, self.projection, run_id, limit)

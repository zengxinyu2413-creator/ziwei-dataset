"""Only locally assigned diagnostic labels and numeric counters cross the boundary."""
class Progress:
    def __init__(self, stage):
        self.stage = stage
        self.bytes = self.rows = self.validated = self.http = 0

    def message(self):
        return (f'FE_4G_{self.stage} http={self.http} bytes_read={self.bytes} '
                f'rows_read={self.rows} rows_validated={self.validated}')

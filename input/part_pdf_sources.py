"""Known supplier cross-references and retrieval hints; never PDF approvals."""

SUPPLIER_ALIASES = {
    ('DIGIKEY', '8391242ND'): ('TENSILITY', '10-01776'),
}

MANUFACTURER_PDFS = {
    (
        'EATON',
        '3056324',
    ): 'https://assets.alliedelec.com/v1669813893/Datasheets/a4ec4e867a1e8cf1cf278ee99150b5e7.pdf',
    (
        'RSPRO',
        '1242521',
    ): 'https://media.distrelec.com/Web/Downloads/_t/ds/1242521_eng_tds.pdf',
    (
        'SIEMENS',
        '6EP13232BA00',
    ): 'https://media.distrelec.com/Web/Downloads/_t/ds/6EP1323-2BA00_eng_tds.pdf',
    (
        'PHOENIXCONTACT',
        '3022276',
    ): 'https://www.engineercy.com/wp-content/uploads/datasheets/3022276.pdf',
    (
        'SIEMENS',
        '5SY73037',
    ): 'https://my.goagilix.com/assets/ad/3e/ad3e9007-4606-4450-84e0-e6a3f8900034/Sentron_5SY7303-7_Specification_Sheet.pdf',
    (
        'TENSILITY',
        '1001776',
    ): 'https://tensility.s3.amazonaws.com/uploads/pdffiles/10-01776.pdf',
}

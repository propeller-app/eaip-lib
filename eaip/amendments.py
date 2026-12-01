"""
Remove amendment markup from a parsed eAIP page.

Live eAIP pages carry the previous text and the new text together. The old
content is marked ``AmdtDeletedAIRAC`` and the new content
``AmdtInsertedAIRAC``. The page's default stylesheet
(``eAIP-Amdt-hide.css``) hides the deleted content, so the inserted content is
the current value. The classes can be on inline text, whole paragraphs, list
items, table rows, tables or generic blocks.

Parsers must see only the current content. Use
:func:`remove_noncurrent_amendments` immediately after parsing the HTML, before
looking for rows, cells or text.
"""
from bs4 import BeautifulSoup


DELETED_CLASS = 'AmdtDeletedAIRAC'
"""
Class on content that the current eAIP no longer contains.
"""

INSERTED_CLASS = 'AmdtInsertedAIRAC'
"""
Class on content that the current eAIP contains.
"""


def remove_noncurrent_amendments(soup: BeautifulSoup) -> BeautifulSoup:
    """
    Remove deleted amendment content from ``soup`` in place.

    Every element marked :data:`DELETED_CLASS` is removed with its contents.
    Elements marked :data:`INSERTED_CLASS` keep their contents and structure
    (for example an inserted ``<tr>`` stays a row); only the amendment class is
    removed. This also handles deleted and inserted blocks, table rows, cells
    and sections.

    :param soup: Parsed eAIP HTML.
    :return: The same ``soup`` object, for convenient chaining.
    """
    for element in reversed(soup.find_all(class_=DELETED_CLASS)):
        element.decompose()

    for element in soup.find_all(class_=INSERTED_CLASS):
        classes = [value for value in (element.get('class') or [])
                   if value != INSERTED_CLASS]
        if classes:
            element['class'] = classes
        else:
            element.attrs.pop('class', None)

    return soup

## ADDED Requirements

### Requirement: Library facets in the navigation
The application SHALL list the configured facets, the sources and the groups as headings under Library in the left navigation, each value with the number of documents the person may read, SHALL leave out a heading without values, SHALL open and close a heading in place without leaving the page, and SHALL show no separate facet panel on the Library page.

#### Scenario: Open a heading
- **WHEN** a person on the Library page chooses "Groups" in the left navigation
- **THEN** the groups with their document counts appear below it in the navigation and the listed documents stay the same

#### Scenario: Choose a value
- **WHEN** a person chooses the group sales in the navigation
- **THEN** the library lists the documents of sales and the navigation marks that value

#### Scenario: Open a library link
- **WHEN** a person opens a link to the documents of one source
- **THEN** Library and Sources are open in the navigation and that source is marked

### Requirement: Badges show their whole text
The reader application SHALL show the text of every authority, lifecycle, confidentiality and extraction badge in a table in full, and SHALL let such a table that is wider than its page scroll sideways in its own frame instead of cutting the text or widening the page.

#### Scenario: Narrow window
- **WHEN** a person opens the library of the local instance in a window that is too narrow for all columns
- **THEN** every badge shows its whole text and only the table scrolls sideways

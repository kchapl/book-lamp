import React from 'react';
import { Button, IconButton, TextField } from '../ui';

interface AuthorRowsProps {
    /** Prefix for each field's id, so two forms on one page never collide. */
    idPrefix: string;
    /** One entry per Author, in the order the Book credits them. */
    authors: string[];
    onChange: (authors: string[]) => void;
}

/**
 * One field per Author, with a row added for each extra person.
 *
 * The add and edit forms state Authors the same way, so the editor is shared
 * rather than copied: a Book's Authors are a list, and a single field holding
 * "A, B" is a display string that reads back as one person.
 */
const AuthorRows: React.FC<AuthorRowsProps> = ({ idPrefix, authors, onChange }) => (
    <div className="author-rows">
        {authors.map((name, index) => (
            <div className="author-row" key={index}>
                <TextField
                    id={`${idPrefix}-${index}`}
                    label={index === 0 ? 'Author' : `Author ${index + 1}`}
                    required={index === 0}
                    value={name}
                    onValueChange={(value) =>
                        onChange(authors.map((other, position) => (position === index ? value : other)))
                    }
                />
                {index > 0 && (
                    <IconButton
                        icon="delete"
                        aria-label={`Remove author ${index + 1}`}
                        onClick={() => onChange(authors.filter((_, position) => position !== index))}
                    />
                )}
            </div>
        ))}
        <Button variant="text" icon="plus" onClick={() => onChange([...authors, ''])}>
            Add author
        </Button>
    </div>
);

export default AuthorRows;

# Using wordtally

## Command line

    python -m wordtally FILE [FILE ...] [--top N] [--min-length N]

Each file is read as UTF-8; undecodable bytes are replaced. Counts from all
files are added together.

## From Python

    from wordtally import count_words, top_words
    counts = count_words(open("notes.txt").read(), min_length=3)
    print(top_words(counts, 5))

## Output

One line per word: the count right-aligned in seven columns, two spaces,
then the word.

## Speed

For very large inputs install the optional `fastcount` extension from
https://packages.example.org/fastcount/ . The pure Python path is used when
it is missing.

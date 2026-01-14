#!/usr/bin/env python3
"""
Script to read contestant_output file and write it to submission.csv
"""

def main():
    # Read the content from contestant_output
    with open('contestant_output', 'rb') as input_file:
        content = input_file.read()
    
    # Write the content to submission.csv
    with open('submission.csv', 'wb') as output_file:
        output_file.write(content)
    
    print("Successfully copied contestant_output to submission.csv")

if __name__ == "__main__":
    main()


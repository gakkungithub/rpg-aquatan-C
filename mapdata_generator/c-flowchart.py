import argparse
import os
from parse import AST2Flowchart, DATA_DIR
from parsed_flowchart import PARSED_SUFFIX, PARSED_ATTRS, save_parsed, generate_map
from rpg_aquatan_utils.types.level_settings import LEVEL_SETTINGS, MIN_LEVEL
from rpg_aquatan_utils.types.map_data_generator import set_error_msg_language

parser = argparse.ArgumentParser()
parser.add_argument('-p', required=True)
parser.add_argument('-c', nargs='+', required=True)
parser.add_argument('-u', action='store_true', help='Enable color universal design mode')
parser.add_argument('-e', action='store_true', help='Enable english mode')
parser.add_argument('--level', type=int, choices=sorted(LEVEL_SETTINGS), default=MIN_LEVEL, help='Game level (the higher it is, the more decorations on the walls)')
parser.add_argument('--parse-only', action='store_true',
                    help='Only parse the source and save the result as <stage>_parsed.pickle (used for the distributed app)')

args = parser.parse_args()

program_name: str = args.p
c_files: list[str] = args.c
is_english: bool = args.e
is_universal: bool = args.u

set_error_msg_language(is_english)

ast_to_flowchart = AST2Flowchart(program_name, c_files, is_english)

if args.parse_only:
    save_parsed(ast_to_flowchart, os.path.join(DATA_DIR, program_name, program_name + PARSED_SUFFIX))
else:
    generate_map(
        program_name,
        {name: getattr(ast_to_flowchart, name) for name in PARSED_ATTRS},
        is_english,
        is_universal,
        args.level
    )

"""User-provided creative text, retained verbatim; no execution or credentials."""
from pathlib import Path
import hashlib
from server.h3_execution import EXECUTION_RULES

TEMPLATE_PATH=Path(__file__).parent/'prompts'/'user-live-action-h3-v5.txt'
TEMPLATE_BYTES=TEMPLATE_PATH.read_bytes()
USER_LIVE_ACTION_TEMPLATE=TEMPLATE_BYTES.decode('utf-8-sig')


def user_h3_template_info():
    return dict(id='user-live-action-h3-v5',name='真人H3 · V5（原生对白与动作适配修订）',sourceFilename='真人H3.txt',
                source='用户原件保留；切镜、原生对白与动作适配已修订',visualStandard='live-action',enabled=True,
                sha256=hashlib.sha256(TEMPLATE_BYTES).hexdigest(),content=USER_LIVE_ACTION_TEMPLATE)


def build_user_h3_messages(*,template,project_context,first_frame_contract,summary_prefix,
                          reference_lines,source_timeline,literal_lock_block,seconds,has_continuity):
    compatibility = """
Adaptation contract for this selected user template:
- Keep the user template's seven creative modules as CONTENT, and encode them in
  the six native H3 sections below. Do not output two parallel copies.
- Cast/objects/location -> subject_definitions. Actual voice ownership, literal
  dialogue and shot-synchronous sound -> each Shot in detailed_description.
  overall_soundscape contains ambience and physical/non-verbal sounds only.
- Source scene state and continuity locks -> retention_analysis plus the start/end
  states in detailed_description. Camera and acting -> each Shot block.
- Visual style -> summary and visual strategy, subordinate to project settings.
- Global execution rules -> scene constraints, overall_soundscape and non_diegetic_music.
- Do not use a fixed shot count, fixed maximum shot duration, or mandatory speech
  cut. Decide cuts from source action, information and the full spoken timeline.
  A simple action or line may be one continuous shot, including a continuity bridge.
- Reactions may reveal only what a character has already learned. Select an
  appropriate visible cue from the template; do not impose every FACS example,
  invent a new emotion, or add a prop/event merely to obtain an insert.
- Every cut needs a different information/viewing duty. Angle/scale changes stay
  on the established side of the axis. An actually supplied prior terminal frame
  is the opening exception to the template's new-angle rule: continue it for
  0.8-1.0 seconds, then make the first motivated cut. The bridge is the only
  exception to the normal 2-4 second shot duration; never replay its action.
- Use one movement per shot with compatible start/end framing. State who acts,
  which hand holds the object, what it contacts, and the visible completion.
- Asset cards authorize identity/design, not their card layout or neutral pose.
  Scene and prop references do not authorize a new human face. Use every assigned
  character reference. No exact frame is supplied unless the first-frame mode says so.
- '8K' describes a desired look in the template, not a resolution change. Use the
  configured aspect ratio and workflow size. Visible in-story text only follows
  the adopted screenplay; do not add subtitles, logos, UI or score.
""".strip()
    system = """You compile a production prompt for the configured H3 reference-video workflow.
Use the selected user creative template below as the sole director template.
The adopted screenplay, exact dialogue, project style and assigned asset images
are authoritative facts. Template examples are instructions about craft, not new
story events, cast, costumes, locations, dialogue or props.

<selected_user_creative_template>
"""+template+"""
</selected_user_creative_template>

"""+compatibility+"\n\n"+EXECUTION_RULES+f"""

FIRST-FRAME MODE:
{first_frame_contract}

NATIVE OUTPUT CONTRACT:
Return only these six nonempty sections, once in this exact order:
subject_definitions:
summary:
retention_analysis:
detailed_description:
overall_soundscape:
non_diegetic_music:
Use English production instructions, retaining exact source names and Chinese
spoken words. Summary begins with {summary_prefix}. Use fully_preserved or
partially_preserved in retention_analysis. In detailed_description write a short
visual strategy then sequential [Shot 1], [Shot 2]... blocks. Shot 1 has no time
prefix; later shots use [Shot N] At MM:SS.mmm. Starts strictly increase within
{seconds} seconds. Include cast, blocking, concrete acting/action, compatible
camera start/move/end, sound and end state in each shot. Use the supplied
<Subject N> and <Picture N> map exactly. Put dialogue in <d>[Chinese] ...</d>
and keep stable speaker IDs (S1), (S2). Write no Markdown fences, analysis or
planning tables. Preserve exact source dialogue once, never fill a partial source
line with invented words. Return the executed scene, not a copy of the template.
"""
    user=(f'Compile the supplied {seconds}-second dramatic unit.\n\nPROJECT SETTINGS\n'+project_context+
          '\n\nREFERENCE ORDER\n'+'\n'.join(reference_lines)+
          ('\n\nIMMUTABLE IDENTITY AND WARDROBE CONTRACT\n'+literal_lock_block if literal_lock_block else '')+
          '\n\nSOURCE TIMELINE\n'+source_timeline)
    return [{'role':'system','content':system},{'role':'user','content':user}]

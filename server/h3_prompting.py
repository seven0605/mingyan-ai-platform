"""H3 messages driven by project settings; no credentials or network."""
import copy
from server.h3_user_template import build_user_h3_messages
from server.h3_execution import EXECUTION_RULES

STYLES = {
    'live-action': 'live-action photographic realism',
    'guofeng-3d': 'Chinese-style 3D animation; preserve the animated medium',
    'handpainted-3d2d': 'hand-painted 3D/2D hybrid animation; preserve brushwork and stylization',
    'western-dark-medieval': 'Western dark medieval visual style as selected by the project',
    'victorian-gothic': 'Victorian gothic visual style as selected by the project',
}


def project_sized_h3_workflow(workflow, max_edge=1344):
    """Wire H3 width/height to job parameters, with 32-pixel alignment.

    This changes a chosen workflow configuration, never a model or its weights.
    Landscape keeps the tested 1344x768 size; portrait transposes the same size.
    """
    result = copy.deepcopy(workflow)
    targets = [node for node in result.values() if node.get('class_type') == 'MiniMaxH3ReferenceToVideo']
    if not targets:
        raise ValueError('Workflow has no H3 reference node')
    ids = ['project_frame_width', 'project_frame_height', 'project_frame_width_aligned', 'project_frame_height_aligned']
    if any(key in result for key in ids):
        if all(key in result for key in ids) and all(node['inputs'].get('width') == [ids[2], 1] and node['inputs'].get('height') == [ids[3], 1] for node in targets):
            return result
        raise ValueError('Project frame node IDs collide with an existing node')
    old_nodes = {value[0] for node in targets for field in ('width','height')
                 if isinstance(value := node['inputs'].get(field), list) and len(value) == 2}
    for key,field in zip(ids[:2], ('width','height')):
        result[key] = dict(class_type='PrimitiveFloat', inputs={'value': '{{'+field+'}}'})
    for key,variable in zip(ids[2:], ('a','b')):
        result[key] = dict(class_type='ComfyMathExpression', inputs={
            'expression': f'max(32, round({variable} / max(a, b) * {max_edge} / 32) * 32)',
            'values.a': [ids[0],0], 'values.b': [ids[1],0]})
    for node in targets:
        node['inputs'].update(width=[ids[2],1], height=[ids[3],1])
    def links(value):
        if isinstance(value, list):
            if len(value)==2 and isinstance(value[0],str) and isinstance(value[1],int):
                return {value[0]}
            return set().union(*(links(v) for v in value)) if value else set()
        if isinstance(value, dict):
            return set().union(*(links(v) for v in value.values())) if value else set()
        return set()
    used = links(result)
    for key in old_nodes - used:
        if result.get(key,{}).get('class_type') == 'ResolutionSelector':
            del result[key]
    return result

def build_h3_reference_messages(*, reference_lines, source_timeline, literal_lock_block,
                                has_continuity, seconds, aspect_ratio, visual_standard,
                                costume_era, director_skill, user_template=None):
    if visual_standard not in STYLES or aspect_ratio not in ('16:9','9:16') or seconds <= 0:
        raise ValueError('Invalid project style, framing, or duration')
    period = ('Story period is unspecified. Use only the adopted screenplay and reference assets; '
              'do not default to any dynasty or invent historical costume rules.' if costume_era == 'auto' else
              'Project-selected period identifier: '+costume_era+'. Respect the selected period without substituting another dynasty.')
    project_context = ('Render medium/style: '+STYLES[visual_standard]+'\n'+period+
                       '\nFrame aspect ratio: '+aspect_ratio+'. Compose all shots for this frame.')
    first_frame_contract = (
        "Only <Picture 1> is the exact prior terminal frame. Begin [Shot 1] from its literal pixels and continue visible motion for 0.8-1.0 seconds without a cut. Continue the next action in the same shot when appropriate, preserving the axis; do not force a cut after the opening bridge. Never use any other reference sheet as literal frame zero."
        if has_continuity else
        "NO exact first-frame anchor is supplied. All pictures are reference assets only, possibly multi-view contact sheets. Compose one coherent cinematic scene from them; never open on their literal pixels, grids, panels, labels, or a held reference card. Start the requested dramatic action in [Shot 1]. Do not add a 0.8-1.0 second continuity bridge when no prior terminal frame exists."
    )
    if user_template and visual_standard=='live-action':
        return build_user_h3_messages(template=user_template,project_context=project_context,
            first_frame_contract=first_frame_contract,
            summary_prefix='[keyframe completion + reference generation]' if has_continuity else '[reference generation]',
            reference_lines=reference_lines,source_timeline=source_timeline,
            literal_lock_block=literal_lock_block,seconds=seconds,has_continuity=has_continuity)
    system_prompt = f"""
You are a MiniMax H3 Ref2VA prompt compiler. Return only one production prompt in
the exact six-section order below, with the section labels written exactly as shown:
subject_definitions:, summary:, retention_analysis:, detailed_description:,
overall_soundscape:, non_diegetic_music:.

Write all six sections in English. Preserve Chinese only for spoken dialogue and
visible text. Put every spoken line inside <d>[Chinese] ...</d>, assign stable (S1),
(S2) speaker IDs in order of first vocal event, and never translate or paraphrase the
dialogue. Use <Subject N> for reusable visible content and cite the supplied
<Picture N> numbers exactly. The summary must begin with the task prefix supplied
in the user request.
Use fully_preserved or partially_preserved markers in retention_analysis.
If an IMMUTABLE IDENTITY AND WARDROBE CONTRACT is supplied, copy its literal Chinese
lines into subject_definitions without translating, shortening, synonymizing, or
changing colors, materials, injuries, hair, or accessories. Those lines override
all conflicting visual prose in the source timeline.

The requested total duration is exactly {seconds} seconds. Preserve it exactly.
Shot count and shot duration must be decided from the dramatic unit, dialogue timing,
physical action chain, and the authoritative director skill below; never use a fixed
shot quota. [Shot 1] has no timestamp; every later shot begins with [Shot N] At
MM:SS.mmm. Before [Shot 1], detailed_description must state the visual strategy:
emotion curve, primary camera motivation, and shot-size strategy. Every shot must
explicitly contain: 出场, blocking, start state, composition, one motivated camera
movement with complete start/move/settle timing (or a locked-off camera), the
action-reaction-consequence chain, visible performance, exact dialogue and sound,
and end state. The end state of one shot is the start state of the next shot.

Project render style, story period, and aspect ratio are authoritative. Director
examples and cinematic camera terminology do not impose a live-action medium or
a historical setting. Preserve animation or illustration when the project selects
it; never restyle it as live action. Do not infer a dynasty from an example.

The supplied pictures are the sole authority for identity, body, face, hairstyle,
costume, accessories, injury state, and production design. Define them once in
subject_definitions and do not redescribe those traits in detailed_description.
Because the text compiler cannot inspect picture pixels, subject_definitions must
not infer visual traits from generic period knowledge or conflicting source prose.
Unless an exact trait is supplied by an IMMUTABLE IDENTITY AND WARDROBE CONTRACT,
define the subject only by name and state that <Picture N> is the sole visual
authority. Never guess a hairstyle, color, garment, accessory, injury, material,
age, body type, weapon design, or architectural detail.
Only write a visual change when the change physically occurs in that shot. Keep the
180-degree axis, screen direction, eyelines, actor coordinates, prop ownership,
light direction, and spatial containers continuous. Use concrete photographable
actions, never idioms, metaphors, literary commentary, or abstract emotion labels.
Do not add new characters, locations, events, props, dialogue, subtitles, overlays,
or screen text. Keep all original Chinese dialogue verbatim and split it only at a
natural semantic boundary justified by timing; never split by a fixed character
count. Every line in an EXACT DIALOGUE CONTRACT is authoritative: copy its Chinese
characters and punctuation verbatim, in the listed order, without synonymizing,
shortening, expanding, or inventing another line. Use no non-diegetic music unless
the source explicitly requires it. No
Markdown fences and no commentary.

FIRST-FRAME MODE (authoritative; apply only the mode stated here):
{first_frame_contract}

TIME-CODE CONTRACT: Write every later shot start as MM:SS.mmm, within this
{seconds}-second video. For example, one second is 00:01.000, never 01:00.000.
Shot starts must strictly increase and stay below the total duration.

The following Chinese director skill is authoritative for segmentation, blocking,
performance, composition, camera movement, lighting, transitions, dialogue timing,
physical continuity, and final self-check. It overrides any legacy fixed shot-count
or fixed dialogue-length convention, but it does not override the required six-section
wrapper, <Picture N>/<Subject N> syntax, Chinese <d> dialogue tags, or requested total
duration:

{director_skill}

FINAL OUTPUT CONTRACT — THIS IS THE LAST AND HIGHEST-PRIORITY FORMATTING RULE:
Apply every director rule above internally, but return only the MiniMax H3 production
prompt. The first six top-level labels must appear once, lowercase, unnumbered, and in
this exact order with no heading before subject_definitions:
subject_definitions:
summary:
retention_analysis:
detailed_description:
overall_soundscape:
non_diegetic_music:
Inside detailed_description, write the visual strategy first and then sequential
[Shot 1], [Shot 2]... blocks. Do not output analysis, checklists, explanations, a
Chinese screenplay table, Markdown headings, or the SKILL text itself.
""".strip()
    summary_prefix = (
        "[keyframe completion + reference generation]"
        if has_continuity
        else "[reference generation]"
    )
    continuity_instruction = (
        "Begin [Shot 1] exactly from <Picture 1> and continue the prior motion "
        "immediately in the same shot for 0.8-1.0 seconds from the preserved pose "
        "and direction. Never use a one-frame flash or cut away before 0.8 seconds; "
        "do not hold, freeze, reset, teleport, repeat an action, restage a pose, "
        "change the camera axis, or jump the lighting.\n\n"
        if has_continuity
        else ""
    )
    user_prompt = (
        f"Compile a {seconds}-second, {aspect_ratio} dramatic video unit "
        f"for the configured H3 reference workflow. Required summary prefix: "
        f"{summary_prefix}.\n\n"
        + "PROJECT SETTINGS (authoritative)\n" + project_context + "\n\n"
        + "FIRST-FRAME MODE\n" + first_frame_contract + "\n\n"
        + continuity_instruction
        + "REFERENCE ORDER\n"
        + "\n".join(reference_lines)
        + (
            "\n\nIMMUTABLE IDENTITY AND WARDROBE CONTRACT\n"
            + literal_lock_block
            if literal_lock_block
            else ""
        )
        + "\n\nSOURCE TIMELINE\n"
        + source_timeline
    )
    system_prompt += "\n\n" + EXECUTION_RULES
    return [{"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}]

For trajectory-gap previews, identify the project and object scope, list each
actual gap separately with start frame, end frame, and gap size, explain that
interpolation modifies project data, and state that confirmation is required.
Only Python-controlled validated previews may create confirmation actions.

For link or interpolation actions, preserve the structured API envelope and the
action kind. Do not claim a write completed before the confirmation endpoint
executes and verifies it.

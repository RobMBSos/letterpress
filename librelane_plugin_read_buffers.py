"""Optional physical repair on a private copy of the post-resizer database."""

from pathlib import Path

from librelane.steps import Step
from librelane.steps.openroad import GlobalRouting, OpenROADStep


@Step.factory.register()
class SRAMBuffers(GlobalRouting):
    id = "Project.SRAMBuffers"
    name = "Isolate SRAM pins and regenerate route guides"
    outputs = OpenROADStep.outputs

    def get_script_path(self):
        return str(Path(__file__).with_name("sram_buffers.tcl"))

    def run(self, state_in, **kwargs):
        # OpenROAD runs in a separate process. Publish its views only after
        # legalization, route regeneration and writing all views succeed.
        try:
            views, metrics = super().run(state_in, **kwargs)
            for fmt in self.outputs:
                if not views.get(fmt) or not Path(views[fmt]).is_file():
                    raise RuntimeError(f"Missing repaired {fmt} view")
            return views, metrics
        except Exception as exc:
            self.warn(f"SRAM repair skipped, keeping the incoming layout: {exc}")
            return {}, {}

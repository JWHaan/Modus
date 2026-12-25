# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""LibreLane plugin: power hard macros from a single layer of stripes.

Modus.PowerMacros draws the stripes, Modus.CheckPowerGrid then measures the
finished grid. Both are placed in the flow by config.json, see
config_fragment.json.
"""

import hashlib
import os
from decimal import Decimal

from librelane.common import aggregate_metrics
from librelane.config import Variable
from librelane.steps import (
    Odb,
    OdbpyStep,
    OpenROAD,
    OpenROADStep,
    Step,
    StepException,
)

from . import macro_stripes

HERE = os.path.dirname(os.path.abspath(__file__))
METRIC = "design__power_grid_violation__count"
CROSSINGS = "design__power_grid_open_gap_crossing__count"


def borrow(step, *names):
    """Use the variables of another step, so they are declared only once."""
    return [variable for variable in step.config_vars if variable.name in names]


def supply_nets(config):
    """The power nets and the ground nets, as LibreLane's own scripts do."""
    return (
        config["VDD_NETS"] or [config["VDD_PIN"]],
        config["GND_NETS"] or [config["GND_PIN"]],
    )


@Step.factory.register()
class PowerMacros(OdbpyStep):
    """
    Replaces the stripes that pdngen cut at the macros by whole stripes that
    lie on the supply pins of the macros.
    """

    id = "Modus.PowerMacros"
    name = "Power Macros"

    config_vars = (
        borrow(Odb.ApplyDEFTemplate, "FP_DEF_TEMPLATE")
        + borrow(
            OpenROAD.GeneratePDN,
            "PDN_VERTICAL_LAYER",
            "PDN_RAIL_LAYER",
            "PDN_VPITCH",
        )
        + [
            Variable(
                "MACRO_POWER_MAX_GAP",
                Decimal | None,
                "The longest distance between two stripes of one net inside a supply region of a macro. If unset, half of PDN_VPITCH is used.",
                units="µm",
            ),
        ]
    )

    def get_script_path(self):
        return os.path.join(HERE, "draw_power.py")

    def get_command(self):
        power, ground = supply_nets(self.config)
        if len(power) != 1 or len(ground) != 1:
            raise StepException(f"{self.id} supports one power and one ground net.")
        gap = self.config["MACRO_POWER_MAX_GAP"] or self.config["PDN_VPITCH"] / 2
        command = super().get_command() + [
            "--power",
            power[0],
            "--ground",
            ground[0],
            "--stripe-layer",
            self.config["PDN_VERTICAL_LAYER"],
            "--rail-layer",
            self.config["PDN_RAIL_LAYER"],
            "--max-gap",
            str(gap),
        ]
        if template := self.config["FP_DEF_TEMPLATE"]:
            command += ["--def-template", str(template)]
        for macro in (self.config["MACROS"] or {}).values():
            for name in macro.instances:
                command += ["--macro", name]
        return command


@Step.factory.register()
class CheckPowerGrid(OpenROADStep):
    """
    Repeats the grid check of OpenROAD.GeneratePDN on the finished grid and
    replaces its metrics, which were measured before the macros had power.
    """

    id = "Modus.CheckPowerGrid"
    name = "Check Power Grid"

    outputs = []

    config_vars = OpenROADStep.config_vars + [
        Variable(
            "MACRO_POWER_OPEN_GAPS",
            list[str] | None,
            "Gaps between two supply pins of a macro that stripes may cross, because the macro's GDS has no metal there. Each is 'macro layer y0 y1 sha256': the height inside the macro in microns, and the checksum of the GDS that was looked at.",
        ),
    ]

    def get_script_path(self):
        return os.path.join(HERE, "check_grid.tcl")

    def find_crossings(self):
        found = []
        for text in self.config["MACRO_POWER_OPEN_GAPS"] or []:
            gap = macro_stripes.read_open_gap(text)
            macro = (self.config["MACROS"] or {}).get(gap.macro)
            if macro is None or len(macro.gds) != 1 or len(macro.lef) != 1:
                raise macro_stripes.GridError(
                    f"{gap.macro} is not a macro with one GDS and one LEF"
                )
            with open(macro.gds[0], "rb") as file:
                if hashlib.sha256(file.read()).hexdigest() != gap.gds_sha256:
                    raise macro_stripes.GridError(
                        f"the GDS of {gap.macro} is not the one that was looked at"
                    )
            places = []
            for name, instance in macro.instances.items():
                if instance.location is None or instance.orientation is None:
                    raise macro_stripes.GridError(f"{name} has no fixed place")
                orient = getattr(
                    instance.orientation, "value", instance.orientation
                )
                places.append((name, *instance.location, orient))
            with open(macro.lef[0], encoding="utf8") as file:
                found += macro_stripes.find_crossings(gap, file.read(), places)
        return found

    def run(self, state_in, **kwargs):
        views, metrics = super().run(state_in, **kwargs)
        power, ground = supply_nets(self.config)
        uses = [(net, "POWER") for net in power] + [(net, "GROUND") for net in ground]
        metrics[CROSSINGS] = 0
        try:
            crossings = self.find_crossings()
            for net, use in uses:
                faults, crossed = macro_stripes.count_violations(
                    net,
                    self.read(f"{net}-grid-status.txt"),
                    self.read(f"{net}-grid-errors.rpt"),
                    use,
                    crossings,
                )
                metrics[f"{METRIC}__net:{net}"] = faults
                metrics[CROSSINGS] += crossed
        except (OSError, UnicodeError, macro_stripes.GridError) as error:
            raise StepException(f"{self.id}: {error}") from error
        return views, aggregate_metrics(metrics, {METRIC: (0, sum)})

    def read(self, name):
        with open(os.path.join(self.step_dir, name), encoding="utf8") as file:
            return file.read()

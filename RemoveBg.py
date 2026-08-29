import argparse
import sys
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from PIL import Image, ImageChops

RgbColor = tuple[int, int, int]
Span = tuple[int, int]

FormatsSupportingAlpha = {".png", ".webp", ".tif", ".tiff", ".gif", ".ico"}
DefaultMinimumRegion = "0.1%"
ReportedRegionLimit = 12

Opaque = 255
Transparent = 0


class TaggedParser(argparse.ArgumentParser):

    def error(self, message: str) -> NoReturn:
        print(f"[ERROR] {message[:1].upper()}{message[1:]}.", file=sys.stderr, flush=True)
        raise SystemExit(2)


@dataclass(frozen=True)
class MinimumRegion:
    Value: float
    IsPercentage: bool

    def PixelsFor(self, TotalPixels: int) -> int:
        if self.IsPercentage:
            return int(self.Value * TotalPixels)
        return int(self.Value)


@dataclass(frozen=True)
class PixelRegion:
    PixelCount: int
    Spans: tuple[Span, ...]
    TouchesBorder: bool


@dataclass(frozen=True)
class ClearancePlan:
    Mask: Image.Image
    AllRegions: tuple[PixelRegion, ...]
    ClearedRegions: tuple[PixelRegion, ...]
    SparedRegions: tuple[PixelRegion, ...]
    SpeckleRegions: tuple[PixelRegion, ...]
    ThresholdPixels: int


def ParseHexColor(Text: str) -> RgbColor:
    Digits = Text.strip().lstrip("#")
    if len(Digits) == 3:
        Digits = "".join(Character * 2 for Character in Digits)
    if len(Digits) != 6:
        raise argparse.ArgumentTypeError(f"'{Text}' is not a 3- or 6-digit hex color")
    try:
        Red, Green, Blue = (int(Digits[Offset:Offset + 2], 16) for Offset in (0, 2, 4))
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{Text}' is not a valid hex color") from None
    return (Red, Green, Blue)


def ParseHexColorList(Text: str) -> list[RgbColor]:
    Entries = [Entry for Entry in Text.replace(",", " ").split() if Entry]
    if not Entries:
        raise argparse.ArgumentTypeError("no color given")
    return [ParseHexColor(Entry) for Entry in Entries]


def ParseMinimumRegion(Text: str) -> MinimumRegion:
    Value = Text.strip()
    try:
        if Value.endswith("%"):
            Percentage = float(Value[:-1])
            if not 0 <= Percentage <= 100:
                raise argparse.ArgumentTypeError("the percentage must be between 0 and 100")
            return MinimumRegion(Value=Percentage / 100, IsPercentage=True)
        PixelCount = int(Value)
        if PixelCount < 0:
            raise argparse.ArgumentTypeError("the size cannot be negative")
        return MinimumRegion(Value=PixelCount, IsPercentage=False)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"'{Text}' is not a pixel count or a percentage, e.g. 250 or 0.1%"
        ) from None


def FormatHexColor(Color: RgbColor) -> str:
    Red, Green, Blue = Color
    return f"#{Red:02x}{Green:02x}{Blue:02x}"


def BuildColorMask(
    RgbImage: Image.Image, TargetColors: Sequence[RgbColor], Tolerance: int
) -> Image.Image:

    WithinTolerance = [
        Opaque if Distance <= Tolerance else Transparent for Distance in range(256)
    ]
    CombinedMask = Image.new("L", RgbImage.size, Transparent)
    for TargetColor in TargetColors:
        SolidColor = Image.new("RGB", RgbImage.size, TargetColor)
        ChannelDistances = ImageChops.difference(RgbImage, SolidColor)
        RedDistance, GreenDistance, BlueDistance = ChannelDistances.split()
        WorstDistance = ImageChops.lighter(
            ImageChops.lighter(RedDistance, GreenDistance), BlueDistance
        )
        CombinedMask = ImageChops.lighter(CombinedMask, WorstDistance.point(WithinTolerance))
    return CombinedMask


def IsUnclaimed(MaskPixels: bytearray, ClaimedPixels: bytearray, Index: int) -> bool:
    return bool(MaskPixels[Index]) and not ClaimedPixels[Index]


def FindRunStarts(
    MaskPixels: bytearray, ClaimedPixels: bytearray,
    RowStart: int, RowY: int, LeftEdge: int, RightEdge: int,
) -> Iterator[tuple[int, int]]:
    ScanX = LeftEdge
    while ScanX <= RightEdge:
        if IsUnclaimed(MaskPixels, ClaimedPixels, RowStart + ScanX):
            yield (ScanX, RowY)
            while ScanX <= RightEdge and IsUnclaimed(MaskPixels, ClaimedPixels, RowStart + ScanX):
                ScanX += 1
        ScanX += 1


def FindConnectedRegions(
    Mask: Image.Image, ImageWidth: int, ImageHeight: int
) -> list[PixelRegion]:
    MaskPixels = bytearray(Mask.tobytes())
    ClaimedPixels = bytearray(ImageWidth * ImageHeight)
    Regions: list[PixelRegion] = []

    for StartIndex in range(ImageWidth * ImageHeight):
        if not IsUnclaimed(MaskPixels, ClaimedPixels, StartIndex):
            continue

        PendingPixels = [(StartIndex % ImageWidth, StartIndex // ImageWidth)]
        Spans: list[Span] = []
        PixelCount = 0
        TouchesBorder = False

        while PendingPixels:
            CurrentX, CurrentY = PendingPixels.pop()
            RowStart = CurrentY * ImageWidth
            if not IsUnclaimed(MaskPixels, ClaimedPixels, RowStart + CurrentX):
                continue

            LeftEdge = CurrentX
            while LeftEdge > 0 and IsUnclaimed(MaskPixels, ClaimedPixels, RowStart + LeftEdge - 1):
                LeftEdge -= 1

            RightEdge = CurrentX
            while RightEdge < ImageWidth - 1 and IsUnclaimed(
                MaskPixels, ClaimedPixels, RowStart + RightEdge + 1
            ):
                RightEdge += 1

            SpanBegin = RowStart + LeftEdge
            SpanEnd = RowStart + RightEdge + 1
            ClaimedPixels[SpanBegin:SpanEnd] = bytes([Opaque]) * (SpanEnd - SpanBegin)
            Spans.append((SpanBegin, SpanEnd))
            PixelCount += SpanEnd - SpanBegin

            if CurrentY in (0, ImageHeight - 1) or LeftEdge == 0 or RightEdge == ImageWidth - 1:
                TouchesBorder = True

            for NeighbourY in (CurrentY - 1, CurrentY + 1):
                if 0 <= NeighbourY < ImageHeight:
                    PendingPixels.extend(FindRunStarts(
                        MaskPixels, ClaimedPixels,
                        NeighbourY * ImageWidth, NeighbourY, LeftEdge, RightEdge,
                    ))

        Regions.append(PixelRegion(
            PixelCount=PixelCount, Spans=tuple(Spans), TouchesBorder=TouchesBorder,
        ))

    Regions.sort(key=lambda Region: Region.PixelCount, reverse=True)
    return Regions


def BuildMaskFromRegions(
    Regions: Iterable[PixelRegion], ImageWidth: int, ImageHeight: int
) -> Image.Image:
    MaskPixels = bytearray(ImageWidth * ImageHeight)
    for Region in Regions:
        for SpanBegin, SpanEnd in Region.Spans:
            MaskPixels[SpanBegin:SpanEnd] = bytes([Opaque]) * (SpanEnd - SpanBegin)
    return Image.frombytes("L", (ImageWidth, ImageHeight), bytes(MaskPixels))


def CollectPixelIndices(Region: PixelRegion) -> set[int]:
    Indices: set[int] = set()
    for SpanBegin, SpanEnd in Region.Spans:
        Indices.update(range(SpanBegin, SpanEnd))
    return Indices


def FindSpeckleRegions(
    BackgroundMask: Image.Image, CandidateRegions: Iterable[PixelRegion],
    ImageWidth: int, ImageHeight: int, IslandLimit: int,
) -> tuple[PixelRegion, ...]:
    Islands = FindConnectedRegions(
        ImageChops.invert(BackgroundMask), ImageWidth, ImageHeight
    )
    DebrisPixels: set[int] = set()
    for Island in Islands:
        if not Island.TouchesBorder and Island.PixelCount <= IslandLimit:
            DebrisPixels |= CollectPixelIndices(Island)

    return tuple(
        Region for Region in CandidateRegions
        if CollectPixelIndices(Region) <= DebrisPixels
    )


def PlanClearance(
    MatchMask: Image.Image, ImageWidth: int, ImageHeight: int,
    ThresholdPixels: int, ShouldClearSpeckle: bool,
) -> ClearancePlan:
    if ThresholdPixels <= 1:
        return ClearancePlan(
            Mask=MatchMask, AllRegions=(), ClearedRegions=(), SparedRegions=(),
            SpeckleRegions=(), ThresholdPixels=ThresholdPixels,
        )

    AllRegions = tuple(FindConnectedRegions(MatchMask, ImageWidth, ImageHeight))
    ClearedRegions = [R for R in AllRegions if R.PixelCount >= ThresholdPixels]
    SparedRegions = [R for R in AllRegions if R.PixelCount < ThresholdPixels]
    SpeckleRegions: tuple[PixelRegion, ...] = ()

    if ShouldClearSpeckle and ClearedRegions and SparedRegions:
        BackgroundMask = BuildMaskFromRegions(ClearedRegions, ImageWidth, ImageHeight)
        SpeckleRegions = FindSpeckleRegions(
            BackgroundMask, SparedRegions, ImageWidth, ImageHeight, ThresholdPixels
        )

        Speckle = set(SpeckleRegions)
        ClearedRegions += list(SpeckleRegions)
        SparedRegions = [Region for Region in SparedRegions if Region not in Speckle]

    return ClearancePlan(
        Mask=BuildMaskFromRegions(ClearedRegions, ImageWidth, ImageHeight),
        AllRegions=AllRegions,
        ClearedRegions=tuple(ClearedRegions),
        SparedRegions=tuple(SparedRegions),
        SpeckleRegions=SpeckleRegions,
        ThresholdPixels=ThresholdPixels,
    )


def CountTransparentPixels(AlphaChannel: Image.Image) -> int:
    return AlphaChannel.histogram()[Transparent]


def BuildArgumentParser() -> argparse.ArgumentParser:
    Parser = TaggedParser(description="Replace given hex colors with transparency.")
    Parser.add_argument("input", type=Path, help="source image")
    Parser.add_argument(
        "-c", "--color", dest="colors", action="append", type=ParseHexColorList,
        required=True, metavar="HEX",
        help="hex color to knock out; repeatable, or comma-separated in one value",
    )
    Parser.add_argument(
        "-t", "--tolerance", type=int, default=0, metavar="N",
        help="per-channel wiggle room, 0-255 (default: 0 = exact match)",
    )
    Parser.add_argument(
        "-m", "--min-region", type=ParseMinimumRegion,
        default=ParseMinimumRegion(DefaultMinimumRegion), metavar="SIZE",
        help="spare matched regions smaller than this, in pixels or %% of the "
             "image (default: " + DefaultMinimumRegion.replace("%", "%%") + ")",
    )
    Parser.add_argument(
        "--keep-speckle", action="store_true",
        help="also spare small matched regions that lie on the cleared background",
    )
    Parser.add_argument(
        "-a", "--anywhere", action="store_true",
        help="clear every matched pixel, ignoring region size and position",
    )
    Parser.add_argument(
        "--report", action="store_true",
        help="list the matched regions and what happened to each",
    )
    Parser.add_argument(
        "-o", "--output", type=Path,
        help="destination (default: <input>_transparent.png beside the input)",
    )
    Parser.add_argument(
        "-f", "--force", action="store_true",
        help="overwrite the output if it already exists",
    )
    return Parser


def ResolveOutputPath(
    Parser: argparse.ArgumentParser, Arguments: argparse.Namespace
) -> Path:
    OutputPath = Arguments.output or Arguments.input.with_name(
        Arguments.input.stem + "_transparent.png"
    )
    if OutputPath.suffix.lower() not in FormatsSupportingAlpha:
        Parser.error(
            f"extension '{OutputPath.suffix}' cannot store transparency, "
            f"use .png (or .webp/.tif)"
        )
    if OutputPath.exists() and not Arguments.force:
        Parser.error(f"output {OutputPath} already exists, pass --force to overwrite it")
    return OutputPath


def OpenImage(Parser: argparse.ArgumentParser, InputPath: Path) -> Image.Image:
    try:
        return Image.open(InputPath).convert("RGBA")
    except FileNotFoundError:
        Parser.error(f"there's no file at {InputPath}")
    except OSError as Error:
        Parser.error(f"could not read {InputPath}, {Error}")


def DescribeRegion(Region: PixelRegion, Plan: ClearancePlan, TotalPixels: int) -> str:
    if Region in Plan.SpeckleRegions:
        Verdict = "Clearing background speckle of"
    elif Region.PixelCount >= Plan.ThresholdPixels:
        Verdict = "Clearing a region of"
    else:
        Verdict = "Sparing a region of"
    Share = Region.PixelCount / TotalPixels
    return f"{Verdict} {Region.PixelCount:,} px, {Share:.3%} of the image."


def PrintSummary(
    InputPath: Path, OutputPath: Path, TargetColors: Sequence[RgbColor],
    Tolerance: int, Plan: ClearancePlan, ClearedPixels: int,
    TotalPixels: int, ShouldReport: bool,
) -> None:
    ColorList = ", ".join(FormatHexColor(Color) for Color in TargetColors)
    print(f"[OUTPUT] Read {InputPath}.", flush=True)
    print(f"[OUTPUT] Matched {ColorList} at tolerance {Tolerance}.", flush=True)

    if Plan.ThresholdPixels > 1:
        print(f"[OUTPUT] Cleared {len(Plan.ClearedRegions)} regions and spared "
              f"{len(Plan.SparedRegions)} as subject detail, anything under "
              f"{Plan.ThresholdPixels:,} px.", flush=True)
        if Plan.SpeckleRegions:
            print(f"[OUTPUT] Counted {len(Plan.SpeckleRegions)} of those as speckle "
                  f"sitting on the background.", flush=True)
        if ShouldReport:
            for Region in Plan.AllRegions[:ReportedRegionLimit]:
                print(f"[OUTPUT] {DescribeRegion(Region, Plan, TotalPixels)}", flush=True)
            if len(Plan.AllRegions) > ReportedRegionLimit:
                print(f"[OUTPUT] Left {len(Plan.AllRegions) - ReportedRegionLimit:,} "
                      f"smaller regions off this list.", flush=True)
    else:
        print("[OUTPUT] Skipped region filtering, so every matched pixel goes.", flush=True)

    print(f"[OUTPUT] Cleared {ClearedPixels:,} of {TotalPixels:,} pixels, "
          f"{ClearedPixels / TotalPixels:.1%} of the image.", flush=True)
    if ClearedPixels == 0:
        print("[WARN] Nothing was cleared, try a higher --tolerance or a lower "
              "--min-region.", file=sys.stderr, flush=True)
    print(f"[OUTPUT] Wrote {OutputPath}.", flush=True)


def Main(CommandLineArguments: Sequence[str] | None = None) -> int:
    Parser = BuildArgumentParser()
    Arguments = Parser.parse_args(CommandLineArguments)

    TargetColors = [Color for Group in Arguments.colors for Color in Group]
    if not 0 <= Arguments.tolerance <= 255:
        Parser.error("tolerance must be between 0 and 255")

    OutputPath = ResolveOutputPath(Parser, Arguments)
    SourceImage = OpenImage(Parser, Arguments.input)

    ImageWidth, ImageHeight = SourceImage.size
    TotalPixels = ImageWidth * ImageHeight
    OriginalAlpha = SourceImage.getchannel("A")
    AlreadyTransparent = CountTransparentPixels(OriginalAlpha)

    MatchMask = BuildColorMask(
        SourceImage.convert("RGB"), TargetColors, Arguments.tolerance
    )
    ThresholdPixels = 0 if Arguments.anywhere else Arguments.min_region.PixelsFor(TotalPixels)
    Plan = PlanClearance(
        MatchMask, ImageWidth, ImageHeight, ThresholdPixels,
        ShouldClearSpeckle=not Arguments.keep_speckle,
    )

    SourceImage.putalpha(ImageChops.subtract(OriginalAlpha, Plan.Mask))

    OutputPath.parent.mkdir(parents=True, exist_ok=True)
    SourceImage.save(OutputPath)

    ClearedPixels = CountTransparentPixels(SourceImage.getchannel("A")) - AlreadyTransparent
    PrintSummary(
        InputPath=Arguments.input, OutputPath=OutputPath, TargetColors=TargetColors,
        Tolerance=Arguments.tolerance, Plan=Plan, ClearedPixels=ClearedPixels,
        TotalPixels=TotalPixels, ShouldReport=Arguments.report,
    )
    return 0


if __name__ == "__main__":
    sys.exit(Main())

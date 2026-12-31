"""Discover and validate project blueprints."""

import re
import shutil
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Final, Literal, Self
from urllib.parse import urlsplit

import msgspec

from .exceptions import BlueprintDiscoveryError, BlueprintValidationError
from .i18n import gettext, is_language_tag

__all__ = [
    "Artifact",
    "Blueprint",
    "BuildSpec",
    "PatchSpec",
    "ProjectSpec",
    "SourceKind",
    "discover_blueprints",
    "index_blueprints",
    "is_patch_applicable",
    "load_blueprint",
    "load_blueprint_from_bytes",
]

_MANIFEST_FILENAME: Final = "manifest.toml"
_BLUEPRINT_NAME_PATTERN: Final = re.compile(r"^[a-zA-Z0-9_-]+$")
_CONTROL_PATTERN: Final = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def _clean_string(value: str, label: str) -> str:
    if _CONTROL_PATTERN.search(value):
        raise ValueError(gettext("Control characters in {label}").format(label=label))
    return value.strip()


def _relative_path(value: str, label: str) -> PurePosixPath:
    path = PurePosixPath(_clean_string(value, label).replace("\\", "/"))
    if not path.parts or path.is_absolute() or ":" in value or ".." in path.parts:
        raise ValueError(
            gettext("Invalid {label} {value!r}. Expected a relative path without '..'").format(
                label=label, value=value
            )
        )
    return path


def _required_text(value: str, label: str) -> str:
    if not (text := _clean_string(value, label)):
        raise ValueError(gettext("Empty entry in {label}").format(label=label))
    return text


def _clean_strings(values: tuple[str, ...], label: str) -> tuple[str, ...]:
    return tuple(_required_text(value, label) for value in values)


def _lookup[T](language: str, translations: dict[str, T]) -> Iterator[T]:
    """Yield matching entries from most to least specific (RFC 4647)."""
    tag = language.lower()
    while tag and translations:
        if tag in translations:
            yield translations[tag]
        tag = tag.rpartition("-")[0]
        # An extension singleton cannot stand alone after its value is removed
        if len(tag.rpartition("-")[2]) == 1:
            tag = tag.rpartition("-")[0]


type SourceKind = Literal["default", "tag", "custom"]


@dataclass(slots=True, frozen=True)
class _ProjectTranslation:
    language: str
    description: str


@dataclass(slots=True, frozen=True)
class ProjectSpec:
    """Project identity and source repository metadata.

    Attributes:
        name: ASCII letters, digits, underscores and hyphens. Names must be
            unique within a catalog, ignoring case.
        title: Human-readable display title.
        source_url: Git repository URL or local path.
        source_ref: Branch, tag or commit ID. Surrounding whitespace is trimmed
            for default and custom refs but rejected for selected tags.
            Control characters and line breaks are invalid anywhere.
        min_tag: Inclusive lower bound in the version order used by git.list_tags.
        description: Brief summary of the project.
        translations: Localized descriptions provided by the blueprint.
        source_kind: Whether source_ref came from the manifest, a selected tag
            or custom input. Patch patterns match source_ref as stored.
    """

    name: str
    title: str
    source_url: str
    source_ref: str
    min_tag: str | None
    description: str
    translations: tuple[_ProjectTranslation, ...] = field(default=(), kw_only=True)
    source_kind: SourceKind = field(default="default", kw_only=True)

    def __post_init__(self) -> None:
        name = _clean_string(self.name, "name")
        if not _BLUEPRINT_NAME_PATTERN.fullmatch(name):
            raise ValueError(gettext("Invalid blueprint name {name!r}").format(name=self.name))
        url = _clean_string(self.source_url, "source_url")
        if not url:
            raise ValueError(gettext("Field 'source_url' cannot be empty"))
        validate = self.is_valid_tag if self.source_kind == "tag" else self.is_valid_ref
        if not validate(self.source_ref):
            raise ValueError(
                gettext("Invalid Git revision {source_ref!r} in source_ref").format(
                    source_ref=self.source_ref
                )
            )
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "title", _clean_string(self.title, "title") or name)
        object.__setattr__(self, "source_url", url)
        object.__setattr__(self, "source_ref", self.source_ref.strip())
        object.__setattr__(self, "min_tag", _clean_string(self.min_tag or "", "min_tag") or None)
        object.__setattr__(self, "description", _clean_string(self.description, "description"))

    def localized_description(self, language: str) -> str:
        """Try the language tag, then less specific tags, then the manifest description.

        Matching ignores case. For example, pt-BR falls back to pt.
        """
        descriptions = {entry.language.lower(): entry.description for entry in self.translations}
        return next(_lookup(language, descriptions), self.description)

    @staticmethod
    def is_valid_ref(value: str) -> bool:
        """Check ref syntax without querying the repository.

        Surrounding whitespace is ignored, but control characters are rejected
        even at the edges.
        """
        ref = value.strip()
        return (
            bool(ref)
            and not _CONTROL_PATTERN.search(value)
            and not ref.startswith("-")
            and not ref.endswith(".")
            and ref != "@"
            and ".." not in ref
            and "@{" not in ref
            and not any(char in ref for char in " ~^:?*[\\")
            and all(
                part and not part.startswith(".") and not part.endswith(".lock")
                for part in ref.split("/")
            )
        )

    @staticmethod
    def is_valid_tag(value: str) -> bool:
        """Apply the ref syntax checks and reject any surrounding whitespace."""
        return value == value.strip() and ProjectSpec.is_valid_ref(value)


class Artifact(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    """Output path and whether the source may be absent after the build."""

    path: str
    optional: bool = False


@dataclass(slots=True, frozen=True)
class BuildSpec:
    """Container build settings, dependencies and published outputs.

    Shell steps run in /workspace. Submodules map checkout paths to Git URLs.
    Repositories and downloads share a case-insensitive namespace under deps/.
    All three mappings require HTTPS URLs without credentials or malformed host escapes.

    Artifacts map workspace paths to relative output paths. A string destination
    requires the source to exist. Use Artifact with optional=True to allow a
    missing source. Destinations cannot overlap, even if they differ only in case.
    A source ending in /. publishes the directory's contents and may target
    the output root (.) if it is the only artifact.
    """

    build_system: str
    cmake_args: tuple[str, ...]
    default_cflags: str
    default_cxxflags: str
    artifacts: Mapping[str, str | Artifact] = field(hash=False)
    pre_build: tuple[str, ...] = ()
    configure_args: tuple[str, ...] = ()
    post_build: tuple[str, ...] = ()
    submodules: Mapping[str, str] = field(default_factory=dict, hash=False)
    repositories: Mapping[str, str] = field(default_factory=dict, hash=False)
    downloads: Mapping[str, str] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        system = _clean_string(self.build_system, "build_system")
        if not system:
            raise ValueError(gettext("Field 'build_system' in [build] cannot be empty"))
        object.__setattr__(self, "build_system", system)
        object.__setattr__(self, "cmake_args", _clean_strings(self.cmake_args, "build.cmake_args"))
        object.__setattr__(
            self, "default_cflags", _clean_string(self.default_cflags, "default_cflags")
        )
        object.__setattr__(
            self, "default_cxxflags", _clean_string(self.default_cxxflags, "default_cxxflags")
        )
        object.__setattr__(self, "artifacts", self._normalize_artifacts(self.artifacts))
        object.__setattr__(self, "pre_build", _clean_strings(self.pre_build, "build.pre_build"))
        object.__setattr__(
            self, "configure_args", _clean_strings(self.configure_args, "build.configure_args")
        )
        object.__setattr__(self, "post_build", _clean_strings(self.post_build, "build.post_build"))
        for label, sources in (
            ("submodules", self.submodules),
            ("repositories", self.repositories),
            ("downloads", self.downloads),
        ):
            object.__setattr__(self, label, self._normalize_dependencies(label, sources))
        dependency_names: set[str] = set()
        for name in (*self.repositories, *self.downloads):
            key = name.casefold()
            if key in dependency_names:
                raise ValueError(
                    gettext(
                        "Duplicate destination {name!r} in build.repositories or build.downloads"
                    ).format(name=name)
                )
            dependency_names.add(key)

    @staticmethod
    def _normalize_artifacts(
        sources: Mapping[str, str | Artifact],
    ) -> Mapping[str, str | Artifact]:
        if not sources:
            raise ValueError(gettext("[build.artifacts] must declare at least one artifact"))

        artifacts: dict[str, str | Artifact] = {}
        destinations: set[PurePosixPath] = set()
        for src, artifact in sources.items():
            dest = artifact if isinstance(artifact, str) else artifact.path
            source = _relative_path(src, gettext("artifact source")).as_posix()
            # PurePosixPath drops the trailing /. that requests a contents-only copy
            if src.rstrip().rstrip("/\\").endswith(("/.", "\\.")):
                source += "/."
            if source in artifacts:
                raise ValueError(
                    gettext("Duplicate artifact source {source!r}").format(source=source)
                )
            if source.endswith("/.") and dest == ".":
                destination = PurePosixPath(".")
            else:
                destination = _relative_path(dest, gettext("artifact destination"))
            target = PurePosixPath(destination.as_posix().casefold())
            if target in destinations:
                raise ValueError(
                    gettext("Duplicate artifact destination {dest!r}").format(dest=dest)
                )
            destinations.add(target)
            output = destination.as_posix()
            artifacts[source] = (
                Artifact(output, optional=True)
                if isinstance(artifact, Artifact) and artifact.optional
                else output
            )

        for path in destinations:
            for parent in path.parents:
                if parent in destinations:
                    raise ValueError(
                        gettext("Conflicting artifact destinations {parent} and {path}").format(
                            parent=parent, path=path
                        )
                    )

        return MappingProxyType(artifacts)

    @staticmethod
    def _normalize_dependencies(label: str, sources: Mapping[str, str]) -> Mapping[str, str]:
        entries = {}
        for name, url in sources.items():
            path = _relative_path(name, label)
            if (
                path.as_posix() != name
                or name == "-"
                or (label != "submodules" and path.name != name)
            ):
                raise ValueError(
                    gettext("Invalid build.{label} path {name!r}").format(label=label, name=name)
                )
            url = _clean_string(url, label)
            error = gettext("Expected an HTTPS URL without credentials in build.{label}").format(
                label=label
            )
            try:
                parsed = urlsplit(url)
                # urlsplit defers port validation until the port is accessed
                _ = parsed.port
            except ValueError as err:
                raise ValueError(error) from err
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or re.search(r'["<>\\^`{|}]', parsed.hostname)
                # IPv6 scope identifiers use % as a delimiter.
                or (
                    ":" not in parsed.hostname
                    and re.search(r"%(?![0-9a-fA-F]{2})", parsed.hostname)
                )
                or parsed.username is not None
                or any(char.isspace() for char in url)
            ):
                raise ValueError(error)
            entries[name] = url
        return MappingProxyType(entries)


@dataclass(slots=True, frozen=True)
class _PatchTranslation:
    language: str
    title: str | None = None
    description: str | None = None

    @classmethod
    def from_fields(cls, tag: str, file: str, fields: object) -> Self:
        if not isinstance(fields, dict):
            raise ValueError(gettext("Expected a translation table for {file!r}").format(file=file))
        if not fields:
            raise ValueError(gettext("Empty entry in {label}").format(label=file))
        values: dict[str, str] = {}
        for key, value in fields.items():
            label = f"patches.{file!r}.{key!r}"
            if key not in ("title", "description") or not isinstance(value, str):
                raise ValueError(
                    gettext("Invalid field {label}. Use a string for title or description.").format(
                        label=label
                    )
                )
            values[key] = _required_text(value, label)
        return cls(tag, **values)


@dataclass(slots=True, frozen=True)
class PatchSpec:
    """A single .patch filename and its selection rules.

    enabled sets the initial selection. At least one applies_to pattern must
    match the current ref before the patch can be applied, even if selected.
    """

    file: str
    title: str
    description: str
    enabled: bool
    applies_to: tuple[str, ...]
    author: str = ""
    version: str = ""
    date: str = ""
    translations: tuple[_PatchTranslation, ...] = field(default=(), kw_only=True)

    def __post_init__(self) -> None:
        path = _relative_path(self.file, gettext("patch file"))
        file = self.file.strip()
        if path.name != file or path.suffix != ".patch":
            raise ValueError(gettext("Expected a .patch filename, got {file!r}").format(file=file))
        if not self.applies_to:
            raise ValueError(gettext("Empty applies_to for {file!r}").format(file=file))
        object.__setattr__(self, "file", file)
        object.__setattr__(self, "title", _clean_string(self.title, "title") or file)
        object.__setattr__(self, "description", _clean_string(self.description, "description"))
        object.__setattr__(self, "author", _clean_string(self.author, "author"))
        object.__setattr__(self, "version", _clean_string(self.version, "version"))
        object.__setattr__(self, "date", _clean_string(self.date, "date"))
        object.__setattr__(
            self,
            "applies_to",
            _clean_strings(self.applies_to, gettext("applies_to for {file!r}").format(file=file)),
        )

    def localized(self, language: str) -> tuple[str, str]:
        """Return the title and description in that order.

        Each field falls back independently through less specific language tags
        and finally to its manifest value.
        """
        translations = {entry.language.lower(): entry for entry in self.translations}
        title = description = None
        for entry in _lookup(language, translations):
            title = title or entry.title
            description = description or entry.description
            if title and description:
                return title, description
        return title or self.title, description or self.description


def is_patch_applicable(patch: PatchSpec, ref: str) -> bool:
    """Test ref compatibility independently of the patch's enabled flag.

    After trimming whitespace, a nonempty ref must match at least one applies_to
    entry either literally or as a shell pattern. Both comparisons are case-sensitive.
    """
    ref = ref.strip()
    return bool(ref) and any(
        pattern == ref or fnmatchcase(ref, pattern) for pattern in patch.applies_to
    )


class _ProjectSchema(msgspec.Struct, forbid_unknown_fields=True):
    """Project fields accepted in TOML, excluding runtime selections and translations."""

    name: str
    source_url: str
    source_ref: str
    title: str = ""
    min_tag: str | None = None
    description: str = ""

    def to_domain(self) -> ProjectSpec:
        return ProjectSpec(
            name=self.name,
            title=self.title,
            source_url=self.source_url,
            source_ref=self.source_ref,
            min_tag=self.min_tag,
            description=self.description,
        )


class _BuildSchema(msgspec.Struct, forbid_unknown_fields=True):
    build_system: str
    artifacts: dict[str, str | Artifact]
    cmake_args: tuple[str, ...] = ()
    default_cflags: str = ""
    default_cxxflags: str = ""
    pre_build: tuple[str, ...] = ()
    configure_args: tuple[str, ...] = ()
    post_build: tuple[str, ...] = ()
    submodules: dict[str, str] = {}
    repositories: dict[str, str] = {}
    downloads: dict[str, str] = {}

    def to_domain(self) -> BuildSpec:
        return BuildSpec(
            build_system=self.build_system,
            cmake_args=self.cmake_args,
            default_cflags=self.default_cflags,
            default_cxxflags=self.default_cxxflags,
            artifacts=self.artifacts,
            pre_build=self.pre_build,
            configure_args=self.configure_args,
            post_build=self.post_build,
            submodules=self.submodules,
            repositories=self.repositories,
            downloads=self.downloads,
        )


class _PatchSchema(msgspec.Struct, forbid_unknown_fields=True):
    file: str
    title: str = ""
    description: str = ""
    enabled: bool = True
    applies_to: tuple[str, ...] = ("*",)
    author: str = ""
    version: str = ""
    date: str = ""

    def to_domain(self) -> PatchSpec:
        return PatchSpec(
            file=self.file,
            title=self.title,
            description=self.description,
            enabled=self.enabled,
            applies_to=self.applies_to,
            author=self.author,
            version=self.version,
            date=self.date,
        )


class _ManifestSchema(msgspec.Struct, forbid_unknown_fields=True):
    """Manifest sections and defaults before domain validation."""

    project: _ProjectSchema
    build: _BuildSchema | None = None
    patches: tuple[_PatchSchema, ...] = ()


@dataclass(slots=True, frozen=True)
class Blueprint:
    """Immutable project settings and patch selection.

    Equality ignores the directory used to locate patch files. A snapshot
    can therefore compare equal to the blueprint it was copied from.

    Attributes:
        project: Project identity and source revision.
        build: Build settings, absent for project-only manifests.
        patches: Patches in application order. Loaded manifests include disabled patches.
    """

    project: ProjectSpec
    build: BuildSpec | None = None
    patches: tuple[PatchSpec, ...] = ()
    _directory: Path | None = field(default=None, compare=False, repr=False, kw_only=True)

    def __post_init__(self) -> None:
        files: set[str] = set()
        for patch in self.patches:
            key = patch.file.casefold()
            if key in files:
                raise ValueError(gettext("Duplicate patch file {file!r}").format(file=patch.file))
            files.add(key)

    def patch_paths(self) -> tuple[Path, ...]:
        """Return absolute paths for enabled patches matching the ref, in manifest order.

        Raises:
            BlueprintValidationError: If a matching enabled patch has no bound
                directory or fails to resolve to a regular file directly under
                the blueprint's patches directory.
        """
        return tuple(
            self._patch_path(patch)
            for patch in self.patches
            if patch.enabled and is_patch_applicable(patch, self.project.source_ref)
        )

    def snapshot_patches(self, directory: Path) -> Self:
        """Copy patches matching the current ref, including disabled candidates.

        The destination directory must exist and have no patches subdirectory.
        The caller owns cleanup even if copying fails. The returned blueprint
        reads patches from the copies and retains all patch specifications.
        Create a new snapshot from the original blueprint when switching refs.

        Raises:
            BlueprintValidationError: If a candidate is missing, unsafe or unbound.
            OSError: If the patches directory cannot be created or a copy fails.
        """
        directory = directory.resolve()
        target = directory / "patches"
        target.mkdir()
        for patch in self.patches:
            if is_patch_applicable(patch, self.project.source_ref):
                shutil.copyfile(self._patch_path(patch), target / patch.file)
        return replace(self, _directory=directory)

    def with_selected_patches(self, selected: frozenset[PatchSpec]) -> Self:
        """Return only selected patches, enabled and in manifest order.

        Selection does not check ref patterns or access the filesystem.
        """
        patches = tuple(replace(p, enabled=True) for p in self.patches if p in selected)
        return replace(self, patches=patches)

    @classmethod
    def from_mapping(
        cls,
        data: Mapping[str, object],
        *,
        source_name: str = "<data>",
        directory: Path | None = None,
    ) -> Self:
        """Validate manifest fields and optionally bind a directory for patch lookup.

        Relative directories are resolved at load time. Without a directory,
        callers can inspect the manifest but cannot resolve selected patch files.
        source_name identifies the input in validation errors.

        Raises:
            BlueprintValidationError: If the manifest is invalid or the directory cannot
                be resolved.
        """
        try:
            schema = msgspec.convert(data, type=_ManifestSchema)
            return cls(
                project=schema.project.to_domain(),
                build=schema.build.to_domain() if schema.build is not None else None,
                patches=tuple(patch.to_domain() for patch in schema.patches),
                _directory=directory.resolve() if directory is not None else None,
            )
        except (msgspec.ValidationError, ValueError, OSError) as err:
            raise BlueprintValidationError(
                gettext("Invalid manifest in '{source_name}': {error}").format(
                    source_name=source_name, error=err
                )
            ) from err

    def _patch_path(self, patch: PatchSpec) -> Path:
        if self._directory is None:
            raise BlueprintValidationError(
                gettext("Selected patches require a blueprint directory")
            )
        root = self._directory / "patches"
        path = (root / patch.file).resolve()
        if path.parent != root or not path.is_file():
            raise BlueprintValidationError(
                gettext("Missing or unsafe patch: {file}").format(file=patch.file)
            )
        return path


def load_blueprint_from_bytes(
    content: bytes,
    *,
    source_name: str = "<memory>",
    directory: Path | None = None,
) -> Blueprint:
    """Load a UTF-8 TOML manifest without reading translations or patch files.

    As in Blueprint.from_mapping, directory anchors later patch lookups and
    source_name identifies the input in validation errors.

    Raises:
        BlueprintValidationError: If decoding, validation or directory resolution fails.
    """
    try:
        data = msgspec.toml.decode(content)
    except (msgspec.DecodeError, ValueError, RecursionError) as err:
        raise BlueprintValidationError(
            gettext("Invalid manifest in '{source_name}': {error}").format(
                source_name=source_name, error=err
            )
        ) from err

    return Blueprint.from_mapping(data, source_name=source_name, directory=directory)


class _ProjectText(msgspec.Struct, forbid_unknown_fields=True):
    description: str


class _TranslationCatalog(msgspec.Struct, forbid_unknown_fields=True):
    project: _ProjectText | None = None
    patches: dict[str, object] | None = None


def _translation_path(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    if resolved == root or not resolved.is_relative_to(root):
        raise ValueError(gettext("Translation path escapes its directory"))
    return resolved


def _load_translations(directory: Path, blueprint: Blueprint) -> Blueprint:
    descriptions: list[_ProjectTranslation] = []
    entries: dict[str, list[_PatchTranslation]] = {p.file: [] for p in blueprint.patches}
    languages: dict[str, str] = {}
    path = directory
    try:
        root = _translation_path(directory, directory.parent.resolve())
        try:
            catalogs = sorted(root.iterdir(), key=lambda p: p.name)
        except FileNotFoundError:
            return blueprint
        for path in catalogs:
            if not path.name.endswith(".toml"):
                continue
            tag = path.stem
            if not is_language_tag(tag):
                raise ValueError(gettext("Invalid BCP 47 language tag"))
            if previous := languages.get(tag.lower()):
                raise ValueError(
                    gettext("Language tag already used in {file}").format(file=previous)
                )
            languages[tag.lower()] = path.name
            resolved = _translation_path(path, root)
            catalog = msgspec.toml.decode(resolved.read_bytes(), type=_TranslationCatalog)
            if catalog.project is not None:
                text = _required_text(catalog.project.description, "project.description")
                descriptions.append(_ProjectTranslation(tag, text))
                if catalog.patches is None:
                    continue
            if not catalog.patches:
                raise ValueError(gettext("Empty entry in {label}").format(label="patches"))
            for file, fields in catalog.patches.items():
                if file not in entries:
                    raise ValueError(gettext("Unknown patch {file!r}").format(file=file))
                entries[file].append(_PatchTranslation.from_fields(tag, file, fields))
    except (OSError, ValueError, msgspec.DecodeError, RecursionError) as err:
        raise BlueprintValidationError(
            gettext("Invalid translation catalog '{path}': {error}").format(path=path, error=err)
        ) from err

    patches = tuple(replace(p, translations=tuple(entries[p.file])) for p in blueprint.patches)
    project = replace(blueprint.project, translations=tuple(descriptions))
    return replace(blueprint, project=project, patches=patches)


def load_blueprint(blueprint_dir: Path) -> Blueprint:
    """Load manifest.toml and any locales/<language>.toml catalogs.

    Catalog filenames use BCP 47 language tags, unique ignoring case. The locales
    directory must resolve within the blueprint directory and each catalog must
    resolve within locales.

    Raises:
        BlueprintValidationError: If the manifest or a translation catalog cannot be loaded.
    """
    manifest_path = blueprint_dir / _MANIFEST_FILENAME
    try:
        content = manifest_path.read_bytes()
    except OSError as err:
        reason = err.strerror or str(err)
        raise BlueprintValidationError(
            gettext("Failed to read blueprint manifest at '{manifest_path}': {reason}").format(
                manifest_path=manifest_path, reason=reason
            )
        ) from err

    blueprint = load_blueprint_from_bytes(
        content, source_name=str(manifest_path), directory=blueprint_dir
    )
    return _load_translations(blueprint_dir / "locales", blueprint)


def index_blueprints(blueprints: Iterable[Blueprint]) -> dict[str, Blueprint]:
    """Index blueprints by project name, preserving spelling and input order.

    Raises:
        BlueprintValidationError: If two names match case-insensitively and
            could therefore share an output directory.
    """
    by_id: dict[str, Blueprint] = {}
    for blueprint in blueprints:
        name = blueprint.project.name
        key = name.casefold()
        if key in by_id:
            other = by_id[key]
            message = gettext("Duplicate blueprint name '{name}' conflicts with '{other}'").format(
                name=name, other=other.project.name
            )
            if blueprint._directory and other._directory:
                message += " " + gettext("in '{directory}' and '{other_directory}'").format(
                    directory=blueprint._directory, other_directory=other._directory
                )
            raise BlueprintValidationError(message)
        by_id[key] = blueprint
    return {bp.project.name: bp for bp in by_id.values()}


def _iter_blueprint_dirs(blueprints_root: Path) -> Iterator[Path]:
    """Yield existing subdirectories containing a blueprint manifest."""
    try:
        resolved_root = blueprints_root.resolve()
        for entry in sorted(blueprints_root.iterdir(), key=lambda p: p.name):
            manifest = entry / _MANIFEST_FILENAME
            # Either the directory or its manifest can be a link outside the root
            if (
                entry.is_dir()
                and entry.resolve().is_relative_to(resolved_root)
                and manifest.is_file()
                and manifest.resolve().is_relative_to(resolved_root)
            ):
                yield entry
    except OSError as err:
        reason = err.strerror or str(err)
        raise BlueprintDiscoveryError(
            gettext("Cannot read blueprints directory '{blueprints_root}': {reason}").format(
                blueprints_root=blueprints_root, reason=reason
            )
        ) from err


def discover_blueprints(blueprints_root: Path) -> dict[str, Blueprint]:
    """Load blueprints from immediate children of blueprints_root.

    Skip directories and manifests that resolve outside the root.

    Returns:
        Blueprints keyed by project name, ordered by directory name.

    Raises:
        BlueprintDiscoveryError: If `blueprints_root` cannot be accessed or traversed.
        BlueprintValidationError: If a manifest or translation catalog fails to
            load, or project names collide ignoring case.
    """
    return index_blueprints(load_blueprint(path) for path in _iter_blueprint_dirs(blueprints_root))

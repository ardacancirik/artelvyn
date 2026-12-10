using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace Artelvyn.Editor
{
    public static partial class ArtelvynImporter
    {
        private const float TimelineRate = 1000f;
        private const string EventCallback = "OnArtelvynEvent";
        private static readonly EditorCurveBinding SpriteBinding =
            EditorCurveBinding.PPtrCurve(string.Empty, typeof(SpriteRenderer), "m_Sprite");

        [Serializable]
        public sealed class ImportedClip
        {
            public string path;
            public string guid;
            public int duration_ms;
            public bool loop;
            public int event_count;
        }

        private static void ValidateTimeline(SheetSettings sheet, string path)
        {
            int elapsed = 0;
            foreach (Frame frame in sheet.frames)
            {
                if (frame.start_ms != elapsed || frame.duration_ms < 1 || frame.duration_ms > 60_000 ||
                    (frame.events != null && (frame.events.Length > 16 ||
                        frame.events.Any(marker => string.IsNullOrWhiteSpace(marker) || marker.Length > 80))))
                    throw new InvalidDataException("Invalid frame timing or event marker in " + path);
                elapsed += frame.duration_ms;
            }
            if (sheet.schema_version != "1.0.0" || elapsed != sheet.duration_ms)
                throw new InvalidDataException("The sheet's duration or schema version is invalid for " + path);
        }

        private static AnimationEvent[] BuildEvents(SheetSettings sheet)
        {
            return sheet.frames.SelectMany(frame => (frame.events ?? Array.Empty<string>()).Select(marker =>
                new AnimationEvent
                {
                    time = frame.start_ms / TimelineRate,
                    functionName = EventCallback,
                    stringParameter = marker,
                    messageOptions = SendMessageOptions.DontRequireReceiver
                })).ToArray();
        }

        private static AnimationClip FindExistingClip(string spritePath, SheetSettings sheet)
        {
            string path = Path.ChangeExtension(spritePath, ".anim");
            if (File.Exists(path + ".meta") || Directory.Exists(path + ".meta"))
                CheckNoLinks((path + ".meta").Split('/'));
            if (File.Exists(path) || Directory.Exists(path))
                CheckNoLinks(path.Split('/'));

            UnityEngine.Object asset = AssetDatabase.LoadMainAssetAtPath(path);
            if (asset == null && !File.Exists(path) && !Directory.Exists(path) &&
                !File.Exists(path + ".meta") && !Directory.Exists(path + ".meta"))
                return null;
            if (asset is AnimationClip clip && ClipMatches(clip, spritePath, sheet))
                return clip;
            throw new InvalidDataException("A different asset already occupies the animation clip path " + path +
                                           ". Export a new revision or choose a clear import folder.");
        }

        private static bool ClipMatches(AnimationClip clip, string spritePath, SheetSettings sheet)
        {
            var settings = AnimationUtility.GetAnimationClipSettings(clip);
            var bindings = AnimationUtility.GetObjectReferenceCurveBindings(clip);
            if (clip.legacy || clip.frameRate != TimelineRate || settings.loopTime != sheet.loop ||
                ToMilliseconds(clip.length) != sheet.duration_ms ||
                AnimationUtility.GetCurveBindings(clip).Length != 0 || bindings.Length != 1 ||
                bindings[0].path != SpriteBinding.path || bindings[0].type != SpriteBinding.type ||
                bindings[0].propertyName != SpriteBinding.propertyName)
                return false;

            var keys = AnimationUtility.GetObjectReferenceCurve(clip, bindings[0]);
            int terminalTick = sheet.duration_ms - 1;
            int keyCount = sheet.frames.Length + (sheet.frames.Last().start_ms < terminalTick ? 1 : 0);
            if (keys == null || keys.Length != keyCount)
                return false;
            for (int index = 0; index < keys.Length; index++)
            {
                bool terminal = index == sheet.frames.Length;
                Frame frame = sheet.frames[terminal ? index - 1 : index];
                int time = terminal ? terminalTick : frame.start_ms;
                if (ToMilliseconds(keys[index].time) != time ||
                    !(keys[index].value is Sprite sprite) || sprite.name != frame.name ||
                    AssetDatabase.GetAssetPath(sprite) != spritePath)
                    return false;
            }

            var events = AnimationUtility.GetAnimationEvents(clip);
            var expected = BuildEvents(sheet);
            return events.Length == expected.Length && events.Zip(expected, (actual, marker) =>
                ToMilliseconds(actual.time) == ToMilliseconds(marker.time) && actual.functionName == marker.functionName &&
                actual.stringParameter == marker.stringParameter && actual.messageOptions == marker.messageOptions &&
                actual.intParameter == marker.intParameter && actual.floatParameter == marker.floatParameter &&
                actual.objectReferenceParameter == marker.objectReferenceParameter)
                .All(equal => equal);
        }

        private static int ToMilliseconds(float seconds) => (int)Math.Round((double)seconds * TimelineRate);

        private static ImportedClip ImportClip(string spritePath, SheetSettings sheet)
        {
            string path = Path.ChangeExtension(spritePath, ".anim");
            var clip = FindExistingClip(spritePath, sheet);
            if (clip == null)
            {
                var sprites = AssetDatabase.LoadAllAssetsAtPath(spritePath).OfType<Sprite>().ToDictionary(sprite => sprite.name);
                var keys = sheet.frames.Select(frame => new ObjectReferenceKeyframe
                {
                    time = frame.start_ms / TimelineRate,
                    value = sprites[frame.name]
                }).ToList();
                // Unity includes one sample after the last sprite key in the clip length.
                int terminalTick = sheet.duration_ms - 1;
                if (sheet.frames.Last().start_ms < terminalTick)
                    keys.Add(new ObjectReferenceKeyframe { time = terminalTick / TimelineRate, value = keys.Last().value });
                clip = new AnimationClip { name = Path.GetFileNameWithoutExtension(path), frameRate = TimelineRate };
                try
                {
                    AnimationUtility.SetObjectReferenceCurve(clip, SpriteBinding, keys.ToArray());
                    AnimationUtility.SetAnimationEvents(clip, BuildEvents(sheet));
                    var settings = AnimationUtility.GetAnimationClipSettings(clip);
                    settings.loopTime = sheet.loop;
                    AnimationUtility.SetAnimationClipSettings(clip, settings);
                    AssetDatabase.CreateAsset(clip, path);
                    AssetDatabase.SaveAssetIfDirty(clip);
                }
                finally
                {
                    if (!EditorUtility.IsPersistent(clip))
                        UnityEngine.Object.DestroyImmediate(clip);
                }
            }
            return new ImportedClip
            {
                path = path,
                guid = AssetDatabase.AssetPathToGUID(path),
                duration_ms = ToMilliseconds(clip.length),
                loop = AnimationUtility.GetAnimationClipSettings(clip).loopTime,
                event_count = AnimationUtility.GetAnimationEvents(clip).Length
            };
        }
    }
}

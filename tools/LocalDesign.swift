// Offline benchmark bridge. Only the brief, allowed names and repair context reach the model.
import Foundation
import FoundationModels

@Generable
enum Profile: String, Codable {
    case box, cylinder
}

@Generable
struct Body: Codable {
    @Guide(description: "Exact lowercase part identifier from the provided names")
    var id: String
    var profile: Profile
    @Guide(description: "Full X width in mm. For cylinders use the full diameter, never radius.")
    var width: Double
    @Guide(description: "Full Y depth in mm. For cylinders repeat the diameter.")
    var depth: Double
    @Guide(description: "Thickness along Z in mm")
    var height: Double
    var material: String
    var process: String
}

@Generable
struct Assembly: Codable {
    @Guide(description: "One body per requested name, in stacking order from bottom to top")
    var bodies: [Body]
    @Guide(description: "Identifier of the actuator body")
    var driver: String
    @Guide(description: "Identifier of the rotating body")
    var rotor: String
    @Guide(description: "Signed rotation in degrees, positive for counterclockwise seen from above")
    var degrees: Int
    @Guide(description: "Time for the entire rotation in seconds")
    var seconds: Double
    @Guide(description: "Explain assembly and limitations in two sentences")
    var guide: String
}

@Generable
struct Correction: Codable {
    @Guide(description: "New numeric field value satisfying the specified limits, including its sign")
    var value: Double
}

@main
struct LocalDesign {
    static func main() async {
        guard case .available = SystemLanguageModel.default.availability else {
            exit(2)
        }
        let input = FileHandle.standardInput.readDataToEndOfFile()
        if CommandLine.arguments.contains("--correct") {
            let session = LanguageModelSession(instructions: """
                Correct the single field identified by the failed check. Read its required value from the brief.
                The measured value failed. Return the replacement value inside the given bounds.
                For rotation, positive degrees mean counterclockwise viewed from above. Preserve the requested sign.
                """)
            do {
                let answer = try await session.respond(to: String(decoding: input, as: UTF8.self),
                                                       generating: Correction.self)
                FileHandle.standardOutput.write(try JSONEncoder().encode(answer.content))
            } catch {
                exit(1)
            }
            return
        }
        let session = LanguageModelSession(instructions: """
            Design the requested rotary assembly as a vertical stack of solids in millimetres.
            Preserve all dimensions and identifiers. Do not include external items.
            If a previous proposal failed, correct the stated problem and preserve the other features.
            """)
        do {
            let answer = try await session.respond(to: String(decoding: input, as: UTF8.self),
                                                   generating: Assembly.self)
            FileHandle.standardOutput.write(try JSONEncoder().encode(answer.content))
        } catch {
            exit(1)
        }
    }
}

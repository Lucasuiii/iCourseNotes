import XCTest
@testable import ICourseNotes

final class AccountSettingsPageTests: XCTestCase {
    func testWorkbenchRoutesRoundTripWithoutAnOnboardingTab() {
        XCTAssertEqual(WorkbenchTab.settings.settingsPage, .workspace)
        XCTAssertNil(AccountSettingsPage.welcome.workbenchTab)
        for tab in WorkbenchTab.allCases {
            if [.recognize, .sync, .materials].contains(tab) {
                XCTAssertNil(tab.settingsPage)
            } else {
                XCTAssertEqual(tab.settingsPage?.workbenchTab, tab)
            }
        }
        for page in AccountSettingsPage.allCases where page != .welcome {
            XCTAssertEqual(page.workbenchTab?.settingsPage, page)
        }
    }

    func testOnboardingBackNavigationFollowsSetupOrder() {
        let order = AccountSettingsPage.onboardingOrder
        XCTAssertEqual(order, [.welcome, .campus, .courses, .api, .resources, .ready])
        XCTAssertEqual(order.compactMap(\.previousSetupPage), Array(order.dropLast()))
        XCTAssertNil(AccountSettingsPage.workspace.previousSetupPage)
    }

    func testProbeFeedbackPreservesServiceContext() {
        for code in ["direct", "webvpn", "connected"] {
            XCTAssertTrue(AccountSettingsPage.isVerifiedStatus(code))
        }
        XCTAssertFalse(AccountSettingsPage.isVerifiedStatus(nil))
        XCTAssertFalse(AccountSettingsPage.isVerifiedStatus("otp_required"))
        XCTAssertFalse(AccountSettingsPage.isVerifiedStatus("unknown"))
        XCTAssertEqual(AccountSettingsPage.campus.feedback("rejected"), "认证失败，请检查学号和密码")
        XCTAssertEqual(AccountSettingsPage.api.feedback("rejected"), "密钥无效，请检查 API Key")
    }
}
